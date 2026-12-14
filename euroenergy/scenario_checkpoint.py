"""Recover a compact scenario checkpoint after a worker stops mid-archive."""

import json
import struct
import zlib
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from euroenergy.replay import _quarter_hour
from euroenergy.scenario_run import (
    ARCHIVE_NAME, INDEX_NAME, PER_DAY, PROGRESS_NAME, _read_archive_index,
)
from euroenergy.sources import _sha256


LOCAL_HEADER = struct.Struct("<4s5H3I2H")


def _read_committed_member(stream, name, archive_end):
    header = stream.read(LOCAL_HEADER.size)
    if len(header) != LOCAL_HEADER.size:
        raise ValueError(f"{name}: truncated compact archive header")
    signature, _, flags, method, _, _, crc, compressed, length, name_length, extra_length = LOCAL_HEADER.unpack(header)
    if signature != b"PK\x03\x04" or flags & 9 or method != ZIP_DEFLATED:
        raise ValueError(f"{name}: invalid compact archive header")
    if stream.read(name_length) != name.encode("ascii"):
        raise ValueError(f"{name}: unexpected compact archive member")
    stream.seek(extra_length, 1)
    if stream.tell() + compressed > archive_end:
        raise ValueError(f"{name}: member exceeds the committed archive boundary")
    try:
        inflater = zlib.decompressobj(-15)
        payload = inflater.decompress(stream.read(compressed))
    except zlib.error as error:
        raise ValueError(f"{name}: invalid compressed window") from error
    if not inflater.eof or inflater.unused_data or len(payload) != length or zlib.crc32(payload) != crc:
        raise ValueError(f"{name}: committed window checksum or size differs")
    return payload


def recover_scenario_checkpoint(source, input_path, output):
    """Rebuild the indexed prefix and exact carryover state recorded before interruption."""
    source, input_path, output = map(Path, (source, input_path, output))
    if output.exists():
        raise ValueError("Choose a new directory for the recovered checkpoint")
    record = json.loads((source / PROGRESS_NAME).read_text(encoding="utf-8"))
    settings, progress = record["settings"], record["progress"]
    if settings["scenario_sha256"] != _sha256(input_path):
        raise ValueError("The original scenario inputs must match the committed run")
    offset, solved = progress["offset"], progress["solved"]
    start, stop = map(_quarter_hour, (settings["start"], settings["end_exclusive"]))
    if type(offset) is not int or offset <= 0 or offset % PER_DAY or type(solved) is not int or solved <= 0:
        raise ValueError("The recorded progress must end at a complete window before the scenario end")
    resume_at = start + timedelta(days=offset // PER_DAY)
    if resume_at >= stop:
        raise ValueError("The recorded progress must end at a complete window before the scenario end")
    archive_path, index_path = source / ARCHIVE_NAME, source / INDEX_NAME
    archive_bytes, index_bytes = record["archive_bytes"], record["index_bytes"]
    if (type(archive_bytes) is not int or not 0 < archive_bytes <= archive_path.stat().st_size
            or type(index_bytes) is not int or not 0 < index_bytes <= index_path.stat().st_size):
        raise ValueError("The staged archive or index is shorter than its committed prefix")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="scenario-recovery-", dir=output.parent) as temp:
        staged = Path(temp) / "checkpoint"
        staged.mkdir()
        with index_path.open("rb") as stream:
            (staged / INDEX_NAME).write_bytes(stream.read(index_bytes))
        index = _read_archive_index(staged, {
            "export_format": "window_archive_v1", "start": settings["start"], "end_exclusive": resume_at.isoformat(),
            "solved_windows": solved, "intervals": offset,
        })
        if (not index.intervals.eq(PER_DAY).all()
                or index.window.drop_duplicates().tolist() != list(range(1, solved + 1))
                or progress.get("reused", 0) != len(index) - solved):
            raise ValueError("The staged index disagrees with the committed solve counters")
        with archive_path.open("rb") as stream, ZipFile(staged / ARCHIVE_NAME, "w", ZIP_DEFLATED, compresslevel=1) as archive:
            for window in range(1, solved + 1):
                name = f"windows/{window}.npz"
                archive.writestr(name, _read_committed_member(stream, name, archive_bytes))
            if stream.tell() != archive_bytes:
                raise ValueError("The staged members do not end at the committed archive boundary")
        hashes = {name: _sha256(staged / name) for name in (ARCHIVE_NAME, INDEX_NAME)}
        manifest = {"settings": settings, "progress": progress, "sha256": hashes}
        (staged / "checkpoint.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        output.mkdir()
        for name in (ARCHIVE_NAME, INDEX_NAME, "checkpoint.json"):
            (staged / name).rename(output / name)
    return {"checkpoint": str(output), "scenario_sha256": settings["scenario_sha256"], "resumes_at_utc": resume_at.isoformat(),
            "committed_quarters": offset, "committed_windows": len(index), "sha256": hashes}
