"""Package the iotControl NVDA add-on into a distributable `.nvda-addon` archive."""

import ast
import pathlib
import struct
import zipfile


def compile_po_to_mo(po_path: pathlib.Path, mo_path: pathlib.Path) -> pathlib.Path:
	"""Compile a UTF-8 `.po` translation file into a GNU gettext `.mo` binary."""
	messages: dict[str, str] = {}
	current_id: list[str] = []
	current_str: list[str] = []
	section: str | None = None

	def _flush() -> None:
		if section is not None:
			msgid = "".join(current_id)
			msgstr = "".join(current_str)
			if msgstr:
				messages[msgid] = msgstr

	for raw_line in po_path.read_text(encoding="utf-8").splitlines():
		line = raw_line.strip()
		if not line or line.startswith("#"):
			continue
		if line.startswith("msgid "):
			_flush()
			section = "id"
			current_id = [ast.literal_eval(line[6:].strip())]
			current_str = []
		elif line.startswith("msgstr "):
			section = "str"
			current_str = [ast.literal_eval(line[7:].strip())]
		elif line.startswith('"') and line.endswith('"'):
			decoded = ast.literal_eval(line)
			if section == "id":
				current_id.append(decoded)
			elif section == "str":
				current_str.append(decoded)
	_flush()

	keys = sorted(messages.keys())
	ids = b""
	strs = b""
	offsets: list[tuple[int, int, int, int]] = []
	for key in keys:
		k_bytes = key.encode("utf-8")
		v_bytes = messages[key].encode("utf-8")
		offsets.append((len(k_bytes), len(ids), len(v_bytes), len(strs)))
		ids += k_bytes + b"\x00"
		strs += v_bytes + b"\x00"

	keystart = 7 * 4 + 16 * len(keys)
	valuestart = keystart + len(ids)
	koffsets: list[int] = []
	voffsets: list[int] = []
	for klen, koff, vlen, voff in offsets:
		koffsets.extend((klen, keystart + koff))
		voffsets.extend((vlen, valuestart + voff))

	header = struct.pack(
		"Iiiiiii",
		0x950412DE,
		0,
		len(keys),
		7 * 4,
		7 * 4 + len(keys) * 8,
		0,
		0,
	)
	mo_data = header + struct.pack(f"{len(koffsets)}i", *koffsets) + struct.pack(f"{len(voffsets)}i", *voffsets) + ids + strs
	mo_path.parent.mkdir(parents=True, exist_ok=True)
	mo_path.write_bytes(mo_data)
	return mo_path


def build() -> pathlib.Path:
	root = pathlib.Path(__file__).resolve().parent
	dist_dir = root / "dist"
	dist_dir.mkdir(exist_ok=True)
	output_path = dist_dir / "iotControl-1.3.0.nvda-addon"

	addon_dir = root / "addon"
	manifest_path = root / "manifest.ini"

	for po_file in addon_dir.rglob("*.po"):
		compile_po_to_mo(po_file, po_file.with_suffix(".mo"))

	with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
		zf.write(manifest_path, "manifest.ini")
		for pattern in ("*.py", "*.mo"):
			for file_path in sorted(addon_dir.rglob(pattern)):
				if "__pycache__" in file_path.parts:
					continue
				arcname = file_path.relative_to(addon_dir).as_posix()
				zf.write(file_path, arcname)

	return output_path


if __name__ == "__main__":
	built = build()
	print(f"Built: {built}")
