"""Package the iotControl NVDA add-on into a distributable `.nvda-addon` archive."""

import pathlib
import zipfile


def build() -> pathlib.Path:
	root = pathlib.Path(__file__).resolve().parent
	dist_dir = root / "dist"
	dist_dir.mkdir(exist_ok=True)
	output_path = dist_dir / "iotControl-1.1.0.nvda-addon"

	addon_dir = root / "addon"
	manifest_path = root / "manifest.ini"

	with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
		zf.write(manifest_path, "manifest.ini")
		for file_path in sorted(addon_dir.rglob("*.py")):
			if "__pycache__" in file_path.parts:
				continue
			arcname = file_path.relative_to(addon_dir).as_posix()
			zf.write(file_path, arcname)

	return output_path


if __name__ == "__main__":
	built = build()
	print(f"Built: {built}")
