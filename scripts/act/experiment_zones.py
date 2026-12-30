"""Field evaluation positions, in shelf order. Never used as policy inputs."""

# Prefix, dataset group name and display name. Match the five IL collection groups.
REGIONS = {
    "L": ("left", "왼쪽"),
    "LC": ("left-center", "왼쪽–가운데"),
    "C": ("center", "가운데"),
    "RC": ("right-center", "가운데–오른쪽"),
    "R": ("right", "오른쪽"),
}
AREAS = {code: names[0] for code, names in REGIONS.items()}
NUMBERS = range(1, 10)
ZONE_REGION = {f"{code}{i}": code for code in REGIONS for i in NUMBERS}
ZONE_HINT = " / ".join(f"{code}1–{code}9" for code in REGIONS)
