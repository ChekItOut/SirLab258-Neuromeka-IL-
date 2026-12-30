"""Offline ACT trace checks and controlled temporal replay. Never opens a device."""
import argparse
import fcntl
import json
from pathlib import Path

import h5py
import numpy as np
import torch

from tools.diagnostics.act_decoder_dropout_check import load_policy
from tools.diagnostics.act_multiplacement_eval import CAMERAS, decode, inputs, forward, path_for
from scripts.act.infer_temporal import COEFFICIENT, _TemporalEnsembler


ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd"
VEL = "observation.qvel"
POS = "observation.qpos"
PREV = "observation.prev_gripper_command"


def read_trace(file, checkpoint):
    doc = json.loads(file.read_bytes())
    meta = doc["metadata"]
    field = meta.get("field_trial", {})
    if Path(meta["checkpoint"]).resolve() != checkpoint.resolve():
        raise ValueError("Checkpoint differs from the selected run")
    if (meta.get("temporal_ensemble_coeff") != COEFFICIENT or meta["chunk_size"] != 20
            or field.get("basket_position") != "left"):
        raise ValueError("Expected left placement and standard 20-slot Temporal policy")
    rgb = field.get("policy_rgb")
    if not rgb or field.get("policy_input_export_error") or field.get("prediction_export_error"):
        raise ValueError("Missing policy inputs or raw chunks. Inspect metadata.field_trial")
    rows = [r for r in doc["frames"] if r["phase"] == "policy" and r.get("sdk_acknowledged")]
    if not rows:
        raise ValueError("No acknowledged policy actions")
    pics = []
    camera_stats = {}
    for key in CAMERAS:
        name = key.split(".")[-1]
        im = np.load(file.parent / rgb["directory"] / rgb["cameras"][name]["file"], mmap_mode="r")
        if im.dtype != np.uint8 or im.shape != (rgb["frames"], 224, 224, 3):
            raise ValueError(f"Inconsistent capture shape or pixel type for {name}")
        pics.append(im)
        meta_frames = [r["camera"][name] for r in rows]
        seq = np.array([s["frame_number"] for s in meta_frames])
        age = [1000 * (r["policy_started_host_s"] - cam["received_host_s"]) for r,cam in zip(rows,meta_frames)]
        camera_stats[name] = dict(repeated_frames=int(np.count_nonzero(np.diff(seq) == 0)),
                                  receive_age_ms_median_p95_max=np.percentile(age,[50,95,100]).round(3).tolist())
    if [r["policy_rgb_index"] for r in rows] != list(range(len(rows))) or len(rows)>rgb["frames"]:
        raise ValueError("Non-contiguous RGB or policy rows. Temporal alignment is not guaranteed.")
    return rows, pics, dict(metadata=meta, acknowledged=len(rows), captures=rgb["frames"],
                            policy_rows=sum(r["phase"]=="policy" for r in doc["frames"]),
                            camera_timing=camera_stats)


def field_batch(rows, pics, device):
    idx = [r["policy_rgb_index"] for r in rows]
    data = {k: torch.from_numpy(img[idx]).to(device).permute(0,3,1,2).contiguous().float()/255
            for k,img in zip(CAMERAS,pics)}
    for key,logged in [(POS,"observed_q_deg"),(VEL,"observed_qdot_deg_s"),(PREV,"policy_prev_gripper_command")]:
        arr = np.array([r[logged] for r in rows])
        if key != PREV:
            arr = np.deg2rad(arr)
        data[key] = torch.as_tensor(arr, device=device, dtype=torch.float32).reshape(len(idx),-1)
    return data


def summarize(rows, report):
    arr = lambda key: np.asarray([r[key] for r in rows])
    t = arr("sdk_sent_host_s") - rows[0]["sdk_sent_host_s"]
    p = arr("observed_tcp_mm_deg")[:,:3]
    target = arr("sdk_target_tcp_mm_deg")[:,:3]
    latest = arr("latest_prediction_tcp_mm_deg")[:,:3]
    raw = arr("raw_action_chunk")
    if raw.shape != (len(rows),20,10) or not np.isfinite(raw).all():
        raise ValueError("Expected a finite 20 x 10 chunk for each tick")
    ensemble = arr("ensembled_raw_action")
    reconstructed = []
    for i in range(len(rows)):
        starts = np.arange(max(i-19,0),i+1)
        reconstructed.append(np.average(raw[starts,i-starts],axis=0,weights=np.exp(-COEFFICIENT*np.arange(len(starts)))))
    err = float(np.max(abs(np.array(reconstructed)-ensemble)))
    if err>1e-4:
        raise ValueError(f"Temporal normalized action mismatch {err}")
    grip = arr("gripper_command")
    close = np.flatnonzero(grip == 0)
    stop = int(close[0]) if len(close) else len(rows)-1
    report.update(send_span_s=float(t[-1]),temporal_max_abs_error=err,
                  sdk_intervals_ms_median_p95_max=np.percentile(np.diff(t)*1000,[50,95,100]).tolist() if len(rows)>1 else [],
                  first_lead_mm=float(target[0,0]-p[0,0]),early_min_dx_mm=float(p[t<1,0].min()-p[0,0]),
                  first_close_s=float(t[stop]) if len(close) else None,
                  first_close_or_end_tcp=p[stop].tolist(),latest_close_ticks=int((raw[:,0,-1]<.5).sum()),
                  sent_close_ticks=int((grip==0).sum()),last_tcp=p[-1].tolist())
    stages = {}
    for x in [315,400,580,600,640,650,700,750,800,825,850]:
        idx = np.flatnonzero(p[:stop+1,0]>=x)
        if len(idx):
            stages[f"x{x}"] = int(idx[0])
    if "x600" in stages:
        i=stages["x600"]
        j=stages.get("x650",stop)
        if t[j]-t[i]>3:
            stages["dwell"] = int((i+j)//2)
    stages["close" if len(close) else "last"] = stop
    report["stages"] = {k:dict(tick=i,t_s=float(t[i]),tcp=p[i].tolist(),latest=latest[i].tolist(),
                                sdk=target[i].tolist(),raw_grip=float(raw[i,0,-1]),ensemble_grip=float(ensemble[i,-1]))
                         for k,i in stages.items()}
    if "x580" in stages and "x650" in stages:
        report["crossing_580_650_seconds"]=float(t[stages["x650"]]-t[stages["x580"]])
    if "x825" in stages and "x650" in stages:
        i,j=stages["x650"],stages["x825"]
        sl=slice(i,j+1)
        report["side_650_825"]=dict(ticks=j+1-i,tcp_dy=float(p[j,1]-p[i,1]),sdk_dy=float(target[j,1]-target[i,1]),
            latest_dy=float(latest[j,1]-latest[i,1]),latest_y_lower=int((latest[sl,1]<p[sl,1]).sum()),
            sdk_y_lower=int((target[sl,1]<p[sl,1]).sum()),
            median_latest_lead_y=float(np.median(latest[sl,1]-p[sl,1])),
            median_sent_lead_y=float(np.median(target[sl,1]-p[sl,1])))
    return stages,p


def reference_windows():
    # Use only left, open-gripper demo history through the first close command.
    demos=[]
    for ep in range(30):
        with h5py.File(path_for(ep)) as f:
            close=int(np.flatnonzero(f["action.gripper_command"][:,0]==0)[0])
            demos.append(f["observation.end_position"][:close+1]*1000)
    return demos


def compare(policy, live, recorded, demos, tcp):
    # Match by 20-tick TCP position history only, not by the output being tested.
    ranks=[]
    for ep,xyz in enumerate(demos):
        windows=np.lib.stride_tricks.sliding_window_view(xyz,20,axis=0).transpose(0,2,1)
        gap=np.sqrt(np.mean(np.sum((windows-tcp)**2,axis=2),axis=1))
        k=int(np.argmin(gap))
        ranks.append((float(gap[k]),ep,k))
    versions=[live]
    names=["recorded"]
    matches=[]
    for distance,ep,k in sorted(ranks)[:3]:
        with h5py.File(path_for(ep)) as f:
            demo=inputs(f,slice(k,k+20),policy)
        matches.append(dict(ep=ep,end=k+19,tcp_history_rms_mm=round(distance,2)))
        for name,keys in [("qdot",[VEL]),("q",[POS]),("cam1",CAMERAS[:1]),("cam2",CAMERAS[1:]),
                          ("both_rgb",CAMERAS),("q_and_qdot",[POS,VEL])]:
            names.append(name)
            versions.append({key:demo[key] if key in keys else value for key,value in live.items()})
    outputs=[]
    for start in range(0,len(versions),3):
        batch={k:torch.cat([a[k] for a in versions[start:start+3]]) for k in live}
        outputs.append(forward(policy,batch))
    chunks=torch.cat(outputs).reshape(len(versions),20,20,-1)
    temporal=_TemporalEnsembler(20)
    for tick in range(20):
        cmd=temporal.update(chunks[:,tick])
    xyz=decode(policy,cmd)[0][:,0]
    latest=decode(policy,chunks[:,-1,:1])[0][:,0]
    grip=cmd[:,0,-1].cpu().numpy()
    error=float(np.max(abs(xyz[0]-recorded["sdk_target_tcp_mm_deg"][:3])))
    raw=chunks[0,-1].cpu().numpy()
    raw_error=float(np.max(abs(raw-np.asarray(recorded["raw_action_chunk"]))))
    latest_error=float(np.max(abs(latest[0]-recorded["latest_prediction_tcp_mm_deg"][:3])))
    if max(error,latest_error)>.15 or raw_error>.015:
        raise ValueError(f"Replay differs from log: SDK {error}, latest {latest_error} mm, raw {raw_error}")
    changes={}
    for key in dict.fromkeys(names[1:]):
        sel=np.array(names)==key
        changes[key]=dict(median_xyz_mm=np.median(xyz[sel]-xyz[0],axis=0).round(3).tolist(),
                          per_demo_delta_xyz_mm=(xyz[sel]-xyz[0]).round(3).tolist(),
                          median_latest_xyz_mm=np.median(latest[sel]-latest[0],axis=0).round(3).tolist(),
                          grip_open_score_changes=(grip[sel]-grip[0]).round(4).tolist())
    return dict(replay_max_mm=error,latest_max_mm=latest_error,raw_max_norm=raw_error,matches=matches,
                temporal_input_swap=changes)


@torch.inference_mode()
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace",type=Path)
    parser.add_argument("--parent-test",action="store_true",help="Use the archived parent model for a recorder self-test")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    if args.parent_test and args.output is None:
        parser.error("Specify a separate --output for the parent self-test")
    info=json.loads((RUN/"run.json").read_text())
    checkpoint=Path(info["parent_checkpoint" if args.parent_test else "checkpoint"])
    output=args.output or args.trace.with_name("diagnosis.json")
    if output.resolve()==args.trace.resolve():
        parser.error("Output must be distinct from the source trace")
    # Do not share compute resources with this experiment's foreground capture.
    session = ROOT / "tmp/act/left-center-60-v2-diagnosis"
    session.mkdir(parents=True, exist_ok=True)
    capture_guard = (session / "capture.lock").open("a")
    try:
        fcntl.flock(capture_guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error("V2 recording or replay is active. Run offline analysis after it finishes.")
    rows,pics,report=read_trace(args.trace,checkpoint)
    stages,p=summarize(rows,report)
    report["note"]="Swaps are sensitivity tests on 20 recorded inputs. Inspect matching distances. No closed-loop or actual handle-position inference."
    report["probe"]={}
    torch.set_num_threads(3)
    device="cuda" if not args.parent_test and torch.cuda.is_available() else "cpu"
    policy=load_policy(checkpoint).to(device).eval()
    demos=reference_windows()
    for name in ("x580","x600","dwell","x640","x650","x700","x750","x800","x825","x850","close","last"):
        i=stages.get(name,-1)
        if i<19:
            continue
        sl=slice(i-19,i+1)
        live=field_batch(rows[sl],pics,device)
        report["probe"][name]=compare(policy,live,rows[i],demos,p[sl])
    pending=output.with_suffix(".json.tmp")
    pending.write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False)+"\n")
    pending.replace(output)
    capture_guard.close()
    print(f"진단 저장 완료  {output}")
    print("정책 송신",len(rows),"최초 닫힘 시각(초)",report["first_close_s"])
    print("X 650→825",report.get("side_650_825","구간 미통과"))


if __name__=="__main__":
    main()
