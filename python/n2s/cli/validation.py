"""Dispatch CLI validation to the contracts used by the corresponding exporter."""

from pathlib import Path
from zipfile import BadZipFile, ZipFile

from n2s.core.loader import PackageLoadError, load_package
from n2s.core.validate import ValidationReport, validate_package
from n2s.player.archive import windows_story
from n2s.player.web import load_static_player


def validate_delivery(
    path: Path, *, target_runtime: str, strict: bool, public: bool
) -> ValidationReport:
    try:
        options = {"target_runtime": target_runtime, "strict": strict, "public": public}
        windows = path.is_dir() and (path / "game.storypack").is_file() and any(path.glob("*.exe"))
        if path.is_file() and path.suffix.lower() == ".zip":
            with ZipFile(path) as archive:
                windows = "game.storypack" in archive.namelist()
        if windows:
            with windows_story(path, strict=strict or public) as story:
                return validate_package(story, **options)
        if path.is_dir() and not (path / "manifest.json").is_file():
            if (path / "package.json").is_file() or (path / "index.html").is_file():
                pkg = load_static_player(path, strict=strict, public=public)
                if (path / "windows.zip").is_file():
                    with windows_story(path / "windows.zip", strict=strict or public) as story:
                        report = validate_package(story, **options)
                        if not report.ok:
                            return report
                        desktop = load_package(story)
                        if (desktop.manifest, desktop.chapters, desktop.scenes) != (
                            pkg.manifest,
                            pkg.chapters,
                            pkg.scenes,
                        ):
                            raise PackageLoadError(
                                "windows.zip", "桌面和网页作品不一致", "WEB_DESKTOP"
                            )
                return validate_package(pkg, **options)
            from n2s.cli.validate_plugins import PLUGIN_DIRS, validate_plugins

            if (path / "library.json").is_file() or any(
                (path / sub).is_dir() for sub in PLUGIN_DIRS
            ):
                return validate_plugins(path, strict=strict, public=public)
        return validate_package(path, **options)
    except PackageLoadError as exc:
        report = ValidationReport(ok=False)
        report.add_issue("error", exc.code, exc.path, "/", exc.reason)
    except (OSError, ValueError, BadZipFile) as exc:
        report = ValidationReport(ok=False)
        report.add_issue("error", "DELIVERY_READ", str(path), "/", str(exc))
    return report
