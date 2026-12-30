"""Shared production source inventory for building and checking a bundle."""

PACKAGES = {
    "rl_timeline": ("index", "reader", "sequential"),
    "rl_session": ("session", "tools"),
    "rl_audio": ("window",),
    "rl_preview": ("mapping",),
    "rl_clip": ("preview", "sound", "writer"),
    "rl_camera": ("calibration", "intervals", "plane", "detector", "photometry", "similarity"),
    "rl_camera_history": ("changes", "codec", "impact", "journal", "legacy", "review"),
    "rl_camera_store": ("axis", "detached"),
}


def required_media(root):
    base = root / "components"
    files = [base / "rl_capture.py", base / "rl_sample.py"]
    for folder, modules in PACKAGES.items():
        files.extend(base / folder / (name + ".py") for name in ("__init__", *modules))
    return files


def required_sample(root):
    return [*required_media(root), root / "src/core/rl_sample_job.py", root / "src/core/rl_quality.py",
            root / "src/core/rl_camera_commands.py", root / "src/core/rl_camera_jobs.py",
            root / "src/core/rl_camera_impact_page.py", root / "src/core/rl_camera_frame.py",
            root / "src/core/rl_camera_archive.py", root / "src/core/rl_camera_page.py",
            root / "src/core/rl_camera_session.py", root / "src/core/rl_camera_observation.py",
            *(root / "src/desktop" / name for name in
              ("CameraPage.cs", "CameraProtocol.cs", "CameraClient.cs", "CameraController.cs", "CameraNotice.cs",
               "CameraFrameImage.cs",
               "SampleClient.cs", "SampleRange.cs", "SampleProtocol.cs", "SamplePlayback.cs",
               "SampleResource.cs", "SampleWeb.cs", "HistoryProtocol.cs", "HistoryController.cs",
               "QualityProtocol.cs", "QualityPending.cs", "QualitySession.cs",
               "QualityReview.cs", "QualityDialog.cs", "QualityStudio.cs"))]


def snapshot(root, digest):
    required = set(required_sample(root))
    files = set(required)
    for folder in PACKAGES:
        files.update((root / "components" / folder).rglob("*.py"))
    for folder in ("src", "build-support"):
        files.update((root / folder).rglob("*"))
    present = {f for f in files if f.is_file() and "__pycache__" not in f.relative_to(root).parts}
    # Comparing two matching inventories cannot detect a file missing from both.
    if not required <= present:
        raise ValueError("Incomplete sample pipeline")
    return {f.relative_to(root).as_posix(): digest(f) for f in sorted(present)}
