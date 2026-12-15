"""Worker intro videos & signed invitation letters: safe validation, storage, and zip ingest into Staff Management DB.

Note: Never imports or queries candidate tables directly (`tests/test_lease_source.py` rule); candidate lookups go
through `lease_source.all_candidates_for_matching`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import zipfile
from pathlib import Path

from . import db as dbm, lease_db, lease_source

MAX_VIDEO_BYTES = 100 * 1024 * 1024  # 100 MB per worker video
MAX_PDF_BYTES = 15 * 1024 * 1024     # 15 MB per invitation PDF
MAX_VTT_BYTES = 2 * 1024 * 1024      # 2 MB per WebVTT subtitle file

VIDEO_MIMES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".ogv": "video/ogg",
    ".ogg": "video/ogg",
}
VIDEO_EXTS = set(VIDEO_MIMES) | {".mov"}

_ZIP_TS_RE = re.compile(r"-\d{8}T\d{6}Z-\d+-\d+(?:\s*\(\d+\))?(?:\.zip)?$", re.I)
_INVITE_RE = re.compile(r"(invit|покана)", re.I)
_NOISE_TOKENS = {"snj", "signed", "invitation", "video", "new", "final", "ok"}
_HOMOGLYPHS = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "к": "k", "м": "m", "т": "t"})
_TOKEN_ALIASES = {
    "amith": "amit",
    "bandari": "bhandari",
    "bharath": "bharat",
    "bhushal": "bhusal",
    "bishma": "bhishma",
    "bishwakarma": "bishwokarma",
    "bsnet": "basnet",
    "chaudry": "chaudhary",
    "chaudhari": "chaudhary",
    "chaudary": "chaudhary",
    "gaira": "gaire",
    "gurung": "gurung",
    "kakri": "karki",
    "katri": "khatri",
    "mj": "magar",
    "nishanth": "nishant",
    "rolla": "roka",
    "sabi": "srabi",
    "shreshta": "shrestha",
    "shrestha": "shrestha",
    "soraj": "saroj",
    "sudeep": "sudip",
    "suvadh": "subodh",
    "tapa": "thapa",
    "trisha": "trishna",
    "yonjan": "yonzon",
    "pariyer": "pariyar",
}


def video_mime(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    return VIDEO_MIMES.get(ext, "video/mp4")


def validate_video_bytes(data: bytes, filename: str = "") -> str:
    """Verify container magic bytes + size limit; return safe canonical extension."""
    if not data:
        raise ValueError("Видео: файлът е празен")
    if len(data) > MAX_VIDEO_BYTES:
        raise ValueError(f"Видео: файлът надвишава {MAX_VIDEO_BYTES // (1024 * 1024)} MB")
    ext = Path(filename or "").suffix.lower()
    head = data[:32]
    # ISO Base Media (MP4 / M4V / QuickTime MOV): box size + 'ftyp' at bytes 4..8
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if ext == ".mov" or brand == b"qt  ":
            # Browsers play H.264/AAC QuickTime containers reliably when served as .mp4/video/mp4
            return ".m4v" if ext == ".m4v" else ".mp4"
        return ".m4v" if ext == ".m4v" else ".mp4"
    # Matroska / WebM EBML header
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"
    # Ogg container
    if head.startswith(b"OggS"):
        return ".ogv"
    raise ValueError("Видео: невалиден или неподдържан видео формат (очаква се MP4/WebM/OGV)")


def validate_pdf_bytes(data: bytes, label: str = "Покана") -> bytes:
    if not data:
        raise ValueError(f"{label}: файлът е празен")
    if len(data) > MAX_PDF_BYTES:
        raise ValueError(f"{label}: файлът надвишава {MAX_PDF_BYTES // (1024 * 1024)} MB")
    if not data.lstrip()[:8].startswith(b"%PDF-"):
        raise ValueError(f"{label}: качете валиден PDF файл")
    return data


def _safe_rel(sub_dir: Path, root_dir: Path, name: str) -> str:
    rel = Path(sub_dir.relative_to(root_dir)) / name
    return rel.as_posix()


def store_video(files_dir: Path, cid: int, data: bytes, filename: str = "") -> str:
    ext = validate_video_bytes(data, filename)
    vdir = files_dir / "videos"
    vdir.mkdir(parents=True, exist_ok=True)
    name = f"{cid}-video-{secrets.token_hex(8)}{ext}"
    (vdir / name).write_bytes(data)
    return _safe_rel(vdir, files_dir, name)


def store_invitation(files_dir: Path, cid: int, data: bytes) -> str:
    validate_pdf_bytes(data, "Покана")
    idir = files_dir / "invitations"
    idir.mkdir(parents=True, exist_ok=True)
    name = f"{cid}-invitation-{secrets.token_hex(8)}.pdf"
    (idir / name).write_bytes(data)
    return _safe_rel(idir, files_dir, name)


def validate_vtt_bytes(data: bytes) -> bytes:
    """Verify WebVTT subtitle payload; returns normalized UTF-8 bytes."""
    if not data:
        raise ValueError("Субтитри: файлът е празен")
    if len(data) > MAX_VTT_BYTES:
        raise ValueError(f"Субтитри: файлът надвишава {MAX_VTT_BYTES // (1024 * 1024)} MB")
    if b"\x00" in data:
        raise ValueError("Субтитри: невалидни байтове в WebVTT файл")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Субтитри: очаква се UTF-8 WebVTT файл") from exc
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    first = next((ln.strip() for ln in norm.split("\n") if ln.strip()), "")
    if not first.startswith("WEBVTT"):
        raise ValueError("Субтитри: файлът не започва с WEBVTT")
    return (norm.rstrip("\n") + "\n").encode("utf-8")


def store_subtitles(files_dir: Path, cid: int, data: bytes) -> str:
    norm = validate_vtt_bytes(data)
    sdir = files_dir / "subtitles"
    sdir.mkdir(parents=True, exist_ok=True)
    name = f"{cid}-bg-{secrets.token_hex(8)}.vtt"
    (sdir / name).write_bytes(norm)
    return _safe_rel(sdir, files_dir, name)


def clean_rel_path(files_dir: Path, stored_rel: str) -> Path | None:
    """Resolve `stored_rel` safely inside `files_dir`; returns None on traversal/escape or missing file."""
    rel = (stored_rel or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in PurePathParts(rel):
        return None
    root = files_dir.resolve()
    cand = (root / rel).resolve()
    try:
        cand.relative_to(root)
    except ValueError:
        return None
    return cand if cand.is_file() else None


def PurePathParts(rel: str) -> tuple[str, ...]:
    return tuple(p for p in rel.split("/") if p)


def delete_stored(files_dir: Path, stored_rel: str) -> None:
    p = clean_rel_path(files_dir, stored_rel)
    if p is not None:
        p.unlink(missing_ok=True)


def _canon_token(tok: str) -> str:
    t = re.sub(r"[^a-z0-9]", "", tok.lower())
    return _TOKEN_ALIASES.get(t, t)


def normalize_name_tokens(raw: str) -> list[str]:
    s = _ZIP_TS_RE.sub("", (raw or "").strip()).lower().translate(_HOMOGLYPHS)
    s = re.sub(r"\.snj\b", " ", s, flags=re.I)
    raw_toks = [re.sub(r"[^a-z0-9]", "", t) for t in re.split(r"[\s._,()\-]+", s) if t]
    out = []
    for t in raw_toks:
        if not t or t in _NOISE_TOKENS or t.isdigit():
            continue
        out.append(_TOKEN_ALIASES.get(t, t))
    return out


def match_candidate(zip_name: str, candidates: list[dict]) -> tuple[int | None, str]:
    """Match a zip worker label against `candidates` (`id`, `name_lat`). Returns `(cid, reason)`."""
    z_toks = normalize_name_tokens(zip_name)
    if not z_toks:
        return None, "empty-tokens"
    z_set = set(z_toks)
    best_score = 0.0
    scored: list[tuple[float, dict]] = []
    for c in candidates:
        c_toks = normalize_name_tokens(c.get("name_lat") or "")
        if not c_toks:
            continue
        c_set = set(c_toks)
        common = z_set & c_set
        if not common:
            continue
        # Score rewards exact token set parity; penalize partial 1-token matches unless unique exact prefix
        union = z_set | c_set
        jaccard = len(common) / len(union)
        # Boost when all zip tokens appear in candidate name (handles middle/surname variations)
        coverage = len(common) / len(z_set)
        score = round(0.55 * jaccard + 0.45 * coverage + (0.15 if len(common) >= 2 else 0.0), 4)
        if score >= 0.55:
            scored.append((score, c))
            if score > best_score:
                best_score = score
    if not scored:
        return None, "no-match"
    if len(z_set) == 1 and len(scored) > 1:
        return None, f"ambiguous-single-token({len(scored)})"
    top = [c for sc, c in scored if sc >= best_score - 0.01]
    if len(top) == 1:
        return int(top[0]["id"]), f"matched(score={best_score:.2f})"
    # Tie-breaker: require at least 2 matching tokens and prefer exact first+last overlap
    exact_two = [c for c in top if len(set(normalize_name_tokens(c["name_lat"])) & z_set) >= 2]
    if len(exact_two) == 1:
        return int(exact_two[0]["id"]), f"matched-tiebreak(score={best_score:.2f})"
    return None, f"ambiguous({len(top)})"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _existing_sha(files_dir: Path, rel: str) -> str:
    p = clean_rel_path(files_dir, rel)
    return _sha256(p.read_bytes()) if p else ""


def inspect_worker_zips(zip_dir: Path) -> list[dict]:
    """Group all `.zip` archives under `zip_dir` by normalized worker key, keeping sorted zip list & assets."""
    groups: dict[str, dict] = {}
    for zp in sorted(Path(zip_dir).glob("*.zip")):
        worker_raw = _ZIP_TS_RE.sub("", zp.stem).strip()
        toks = normalize_name_tokens(worker_raw)
        key = " ".join(sorted(set(toks))) if toks else zp.stem.lower()
        grp = groups.setdefault(key, {
            "key": key,
            "display_name": worker_raw,
            "zips": [],
            "inner_labels": [],
            "videos": [],
            "invitations": [],
        })
        grp["zips"].append(zp.name)
        try:
            with zipfile.ZipFile(zp) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    ext = Path(info.filename).suffix.lower()
                    if ext == ".pdf":
                        stem = Path(info.filename).stem
                        if stem and stem not in grp["inner_labels"]:
                            grp["inner_labels"].append(stem)
                    if ext in VIDEO_EXTS:
                        data = zf.read(info.filename)
                        grp["videos"].append((zp.name, info.filename, data, _sha256(data)))
                    elif ext == ".pdf" and _INVITE_RE.search(Path(info.filename).name):
                        data = zf.read(info.filename)
                        grp["invitations"].append((zp.name, info.filename, data, _sha256(data)))
        except zipfile.BadZipFile:
            grp.setdefault("bad_zips", []).append(zp.name)
    return list(groups.values())


def ingest_zip_folder(db_path: Path, files_dir: Path, zip_dir: Path, *, dry_run: bool = True) -> dict:
    """Feed intro videos (`video_file`) and invitation letters (`invitation_file`) into the Staff Management DB."""
    conn = dbm.connect(Path(db_path))
    lease_db.init(conn)
    candidates = lease_source.all_candidates_for_matching(conn)
    groups = inspect_worker_zips(Path(zip_dir))

    report = {
        "dry_run": dry_run,
        "zip_groups": len(groups),
        "duplicate_zip_groups": [g["display_name"] for g in groups if len(g["zips"]) > 1],
        "matched_workers": 0,
        "unmatched_workers": [],
        "videos_found": sum(len(g["videos"]) for g in groups),
        "invitations_found": sum(len(g["invitations"]) for g in groups),
        "videos_stored": 0,
        "invitations_stored": 0,
        "skipped_same_hash": 0,
        "errors": [],
        "details": [],
    }

    for g in groups:
        cid, reason = match_candidate(g["display_name"], candidates)
        if cid is None and g.get("inner_labels"):
            inner_hits = {}
            for lbl in g["inner_labels"]:
                icid, ireason = match_candidate(lbl, candidates)
                if icid is not None:
                    inner_hits[icid] = ireason
            if len(inner_hits) == 1:
                cid, ireason = next(iter(inner_hits.items()))
                reason = f"inner-{ireason}"
        if cid is None:
            report["unmatched_workers"].append({"name": g["display_name"], "zips": g["zips"], "reason": reason,
                                                "has_video": bool(g["videos"]), "has_invitation": bool(g["invitations"])})
            continue
        report["matched_workers"] += 1

        # Deduplicate videos/invitations by sha256 across multi-zip exports
        uniq_vids = list({v[3]: v for v in g["videos"]}.values())
        uniq_invs = list({v[3]: v for v in g["invitations"]}.values())

        cur = conn.execute("SELECT video_file, invitation_file, media_consent_at FROM a3_worker WHERE candidate_id=?",
                           (cid,)).fetchone()
        cur_vid = cur["video_file"] if cur else ""
        cur_inv = cur["invitation_file"] if cur else ""
        cur_vid_sha = _existing_sha(files_dir, cur_vid)
        cur_inv_sha = _existing_sha(files_dir, cur_inv)

        vid_action = "none"
        inv_action = "none"

        if uniq_vids:
            _, v_name, v_bytes, v_sha = uniq_vids[0]
            if cur_vid_sha == v_sha:
                vid_action = "unchanged"
                report["skipped_same_hash"] += 1
            else:
                try:
                    validate_video_bytes(v_bytes, v_name)
                    vid_action = "would-store" if dry_run else "stored"
                    if not dry_run:
                        rel_v = store_video(files_dir, cid, v_bytes, v_name)
                        if cur is None:
                            conn.execute("INSERT INTO a3_worker (candidate_id) VALUES (?)", (cid,))
                            cur = {"video_file": "", "invitation_file": "", "media_consent_at": ""}
                        conn.execute(
                            "UPDATE a3_worker SET video_file=?, media_consent_at=CASE WHEN media_consent_at='' "
                            "THEN datetime('now','localtime') ELSE media_consent_at END, "
                            "updated_at=datetime('now','localtime') WHERE candidate_id=?",
                            (rel_v, cid))
                        if cur_vid:
                            delete_stored(files_dir, cur_vid)
                        report["videos_stored"] += 1
                except ValueError as exc:
                    vid_action = f"error:{exc}"
                    report["errors"].append(f"cid={cid} video: {exc}")

        if uniq_invs:
            _, i_name, i_bytes, i_sha = uniq_invs[0]
            if cur_inv_sha == i_sha:
                inv_action = "unchanged"
                report["skipped_same_hash"] += 1
            else:
                try:
                    validate_pdf_bytes(i_bytes, "Покана")
                    inv_action = "would-store" if dry_run else "stored"
                    if not dry_run:
                        rel_i = store_invitation(files_dir, cid, i_bytes)
                        if not conn.execute("SELECT 1 FROM a3_worker WHERE candidate_id=?", (cid,)).fetchone():
                            conn.execute("INSERT INTO a3_worker (candidate_id) VALUES (?)", (cid,))
                        conn.execute(
                            "UPDATE a3_worker SET invitation_file=?, updated_at=datetime('now','localtime') "
                            "WHERE candidate_id=?", (rel_i, cid))
                        if cur_inv:
                            delete_stored(files_dir, cur_inv)
                        report["invitations_stored"] += 1
                except ValueError as exc:
                    inv_action = f"error:{exc}"
                    report["errors"].append(f"cid={cid} invitation: {exc}")

        report["details"].append({
            "candidate_id": cid,
            "zip_worker": g["display_name"],
            "match": reason,
            "video": vid_action,
            "invitation": inv_action,
        })

    if not dry_run:
        conn.commit()
    conn.close()
    return report


def ingest_subtitles_dir(db_path: Path, files_dir: Path, vtt_dir: Path, *, dry_run: bool = True) -> dict:
    """Ingest per-candidate `<candidate_id>.vtt` Bulgarian subtitle files into Staff Management DB."""
    conn = dbm.connect(Path(db_path))
    lease_db.init(conn)
    vtt_root = Path(vtt_dir)
    files = sorted(vtt_root.glob("*.vtt")) if vtt_root.is_dir() else []

    report = {
        "dry_run": dry_run,
        "vtt_files_found": len(files),
        "subtitles_stored": 0,
        "skipped_same_hash": 0,
        "skipped_missing_video": [],
        "skipped_bad_name": [],
        "errors": [],
        "details": [],
    }

    for vp in files:
        if not vp.stem.isdigit():
            report["skipped_bad_name"].append(vp.name)
            continue
        cid = int(vp.stem)
        row = conn.execute(
            "SELECT video_file, video_subtitles_file FROM a3_worker WHERE candidate_id=?", (cid,)
        ).fetchone()
        if not row or not (row["video_file"] or "").strip():
            report["skipped_missing_video"].append({"candidate_id": cid, "file": vp.name})
            continue
        raw = vp.read_bytes()
        try:
            norm = validate_vtt_bytes(raw)
        except ValueError as exc:
            report["errors"].append(f"cid={cid}: {exc}")
            report["details"].append({"candidate_id": cid, "file": vp.name, "status": f"error:{exc}"})
            continue
        new_sha = _sha256(norm)
        cur_rel = (row["video_subtitles_file"] or "").strip()
        cur_path = clean_rel_path(files_dir, cur_rel) if cur_rel else None
        if cur_path is not None and _sha256(cur_path.read_bytes()) == new_sha:
            report["skipped_same_hash"] += 1
            report["details"].append({"candidate_id": cid, "file": vp.name, "status": "unchanged"})
            continue
        if dry_run:
            report["details"].append({"candidate_id": cid, "file": vp.name, "status": "would-store"})
            continue
        rel_s = store_subtitles(files_dir, cid, norm)
        conn.execute(
            "UPDATE a3_worker SET video_subtitles_file=?, updated_at=datetime('now','localtime') WHERE candidate_id=?",
            (rel_s, cid),
        )
        if cur_rel:
            delete_stored(files_dir, cur_rel)
        report["subtitles_stored"] += 1
        report["details"].append({"candidate_id": cid, "file": vp.name, "status": "stored"})

    if not dry_run:
        conn.commit()
    conn.close()
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Ingest worker videos, invitations & WebVTT subtitles into Staff Management DB")
    ap.add_argument("--db", required=True, help="Path to Staff Management docautomate.db")
    ap.add_argument("--files-dir", default="", help="Lease files directory (defaults to <db_dir>/lease)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--dir", default="", help="Folder of worker zip archives")
    src.add_argument("--subtitles-dir", default="", help="Folder of <candidate_id>.vtt Bulgarian subtitle files")
    ap.add_argument("--apply", action="store_true", help="Write files and update DB (default: dry-run)")
    args = ap.parse_args(argv)
    db_path = Path(args.db)
    files_dir = Path(args.files_dir) if args.files_dir else (db_path.parent / "lease")
    if args.subtitles_dir:
        res = ingest_subtitles_dir(db_path, files_dir, Path(args.subtitles_dir), dry_run=not args.apply)
    else:
        res = ingest_zip_folder(db_path, files_dir, Path(args.dir), dry_run=not args.apply)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
