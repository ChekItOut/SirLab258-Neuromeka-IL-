import unittest
from types import SimpleNamespace

import numpy as np

from scripts.act.team_joint import TeamJointTeleop


class TeamJointTests(unittest.TestCase):
    def test_original_node_wire_targets_and_neutral(self):
        # From the installed sirlab258 QPTeleop.control_loop, recording its MoveTeleJ
        # requests with a fake SDK. Start at its Home and initial 1 mm/tick setting.
        jog = TeamJointTeleop()
        jog.reset(jog.parameters["capstone_home_joint_deg"])
        left = (-1., 0., 0., 0., 0., 0., 0.)
        mixed = (0., 0., 0., 820/1023, 2*(13000+32768)/65535-1., -1., 0.)
        neutral = (0.,) * 7
        cases = [
            (left, False, False, [0.075237304, .00082283933, -.00039084916, .15430544, .051857017, -.16269019]),
            (left, False, False, [.18244182, .0015771477, -.00078423688, .39051247, .12627019, -.40395722]),
            (mixed, False, False, [.21519420, -.040495459, -.038665298, .37264833, .15352921, -.51115233]),
            (neutral, False, False, None),
            (neutral, True, False, [.21519420, -.040495459, -.038665298, .37264833, .15352921, -.62574387]),
            (neutral, True, True, None),
        ]
        for axes, x, y, expected in cases:
            sample = SimpleNamespace(axes=axes, x=x, y=y, view=False, share=False)
            jog.observe_buttons(sample, armed=True)
            previous = jog.relative_joint.copy()
            result = jog.prepare(sample, step_mm=1.)
            np.testing.assert_array_equal(jog.relative_joint, previous)
            if expected is None:
                self.assertIsNone(result)
            else:
                np.testing.assert_array_equal(result.astype(np.float32), np.array(expected, dtype=np.float32))
                jog.accept(result)
