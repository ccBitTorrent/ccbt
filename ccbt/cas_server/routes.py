"""CAS HTTP routes implementing the pinned OpenXet contract."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Optional, Union

from aiohttp import web

from ccbt.cas_server.auth import (
    READ,
    WRITE,
    TokenAuth,
    sign_transfer_url,
    verify_transfer_signature,
)
from ccbt.cas_server.store import CasStore
from ccbt.storage.xet_hashing import hash_to_hex, hex_to_hash

logger = logging.getLogger(__name__)

STORE_KEY = web.AppKey("cas_store", CasStore)
AUTH_KEY = web.AppKey("cas_auth", TokenAuth)
SECRET_KEY = web.AppKey("cas_secret", bytes)


def _err(message: str, status: int) -> web.Response:
    return web.json_response({"error": message}, status=status)


def _parse_hash(value: str) -> Optional[bytes]:
    try:
        return hex_to_hash(value)
    except ValueError:
        return None


def _require(request: web.Request, scope: str) -> Optional[web.Response]:
    auth: TokenAuth = request.config_dict[AUTH_KEY]  # type: ignore[assignment]
    if auth.check(request.headers.get("Authorization"), scope):
        return None
    # Signed transfer URLs are capabilities for xorb byte routes only.
    if request.path.startswith("/xorbs/"):
        store_secret: bytes = request.config_dict[SECRET_KEY]  # type: ignore[assignment]
        xorb_hex = request.match_info.get("hash", "")
        if verify_transfer_signature(
            store_secret, xorb_hex, request.query.get("exp"), request.query.get("sig")
        ):
            return None
    return _err("unauthorized", 401)


def _store(request: web.Request) -> CasStore:
    return request.config_dict[STORE_KEY]  # type: ignore[return-value]


async def get_chunk_dedup(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, READ)) is not None:
        return r
    if request.match_info["prefix"] != "default-merkledb":
        return _err("unsupported prefix", 400)
    chunk_hash = _parse_hash(request.match_info["hash"])
    if chunk_hash is None:
        return _err("malformed hash", 400)
    shard = _store(request).shard_for_chunk(chunk_hash)
    if shard is None:
        return _err("chunk not tracked", 404)
    secret: bytes = request.config_dict[SECRET_KEY]  # type: ignore[assignment]
    key = hashlib.sha256(secret + b":shard-hmac").digest()
    return web.Response(
        body=shard.serialize(hmac_key=key), content_type="application/octet-stream"
    )


async def post_xorb(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, WRITE)) is not None:
        return r
    if request.match_info["prefix"] != "default":
        return _err("unsupported prefix", 400)
    xorb_hash = _parse_hash(request.match_info["hash"])
    if xorb_hash is None:
        return _err("malformed hash", 400)
    body = await request.read()
    try:
        inserted = await asyncio.to_thread(_store(request).put_xorb, xorb_hash, body)
    except ValueError as e:
        return _err(str(e), 400)
    return web.json_response({"was_inserted": inserted})


async def head_xorb(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, READ)) is not None:
        return r
    xorb_hash = _parse_hash(request.match_info["hash"])
    if xorb_hash is None:
        return _err("malformed hash", 400)
    size = _store(request).xorb_size(xorb_hash)
    if size is None:
        return _err("xorb not found", 404)
    return web.Response(headers={"Content-Length": str(size)})


async def get_xorb_bytes(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, READ)) is not None:
        return r
    xorb_hash = _parse_hash(request.match_info["hash"])
    if xorb_hash is None:
        return _err("malformed hash", 400)
    store = _store(request)
    range_header = request.headers.get("Range", "")
    if range_header.startswith("bytes="):
        try:
            start_s, end_s = range_header[len("bytes=") :].split("-", 1)
            start = int(start_s)
            end_opt = int(end_s) if end_s else None
            if start < 0:
                return _err("malformed range", 400)
        except ValueError:
            return _err("malformed range", 400)
        try:
            sliced = await asyncio.to_thread(
                store.get_xorb_slice, xorb_hash, start, end_opt
            )
        except ValueError:
            return _err("malformed range", 400)
        except IndexError:
            return _err("range not satisfiable", 416)
        if sliced is None:
            return _err("xorb not found", 404)
        chunk_bytes, actual_start, actual_end, total = sliced
        return web.Response(
            body=chunk_bytes,
            status=206,
            headers={
                "Content-Range": f"bytes {actual_start}-{actual_end}/{total}",
                "Accept-Ranges": "bytes",
            },
            content_type="application/octet-stream",
        )
    raw = await asyncio.to_thread(store.get_xorb, xorb_hash)
    if raw is None:
        return _err("xorb not found", 404)
    return web.Response(
        body=raw,
        headers={"Accept-Ranges": "bytes"},
        content_type="application/octet-stream",
    )


async def post_shard_v1(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, WRITE)) is not None:
        return r
    body = await request.read()
    try:
        result = await asyncio.to_thread(_store(request).put_shard, body)
    except ValueError as e:
        return _err(str(e), 400)
    return web.json_response({"result": result})


async def post_shard_v2(
    request: web.Request,
) -> Union[web.StreamResponse, web.Response]:
    """Public function."""
    if (r := _require(request, WRITE)) is not None:
        return r
    body = await request.read()
    resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
    await resp.prepare(request)
    # NDJSON frames follow the upstream ShardUploadEvent serde shape
    # (xet_client::cas_types): {"type": ...} tagged frames that stock
    # hf_xet parses. A {"status": ...} frame is rejected by hf_xet.
    try:
        await resp.write(b'{"type": "validating", "verified": 0, "total": 1}\n')
        await asyncio.to_thread(_store(request).put_shard, body)
        await resp.write(b'{"type": "validating", "verified": 1, "total": 1}\n')
        await resp.write(b'{"type": "committing", "stage": "uploading"}\n')
        await resp.write(b'{"type": "committing", "stage": "syncing"}\n')
        await resp.write(b'{"type": "result"}\n')
    except ValueError as e:
        await resp.write(
            json.dumps(
                {"type": "error", "message": str(e), "retryable": False}
            ).encode()
            + b"\n"
        )
    await resp.write_eof()
    return resp


def _parse_byte_range(
    request: web.Request, total: int
) -> tuple[Optional[tuple[int, int]], Optional[web.Response]]:
    """Parse ``Range: bytes=start-end`` and validate against ``total``."""
    range_header = request.headers.get("Range", "")
    if not range_header.startswith("bytes="):
        return None, None
    try:
        start_s, end_s = range_header[len("bytes=") :].split("-", 1)
        start = int(start_s)
        end = int(end_s) if end_s else max(0, total - 1)
        if start < 0 or (end_s and end < start):
            return None, _err("malformed range", 400)
    except ValueError:
        return None, _err("malformed range", 400)
    if (start >= total > 0) or start > total:
        return None, _err("range not satisfiable", 416)
    if total == 0:
        return (0, 0), None
    return (start, min(end, total - 1)), None


def _build_reconstruction_plan(
    request: web.Request,
    info,
    byte_range: Optional[tuple[int, int]] = None,
) -> tuple[int, list[dict], dict[str, list[dict]]]:
    """Compute ``(offset_into_first_range, terms_json, xorbs_v2)`` with optional Range slicing."""
    store = _store(request)
    secret: bytes = request.config_dict[SECRET_KEY]  # type: ignore[assignment]
    base = str(request.url.origin())

    terms_out: list[dict] = []
    xorbs_out: dict[str, list[dict]] = {}
    offset_into_first = 0
    found_first = False
    file_cursor = 0

    for term in info.terms:
        term_start_byte = file_cursor
        term_end_byte = file_cursor + term.unpacked_length
        file_cursor = term_end_byte

        if byte_range is not None:
            req_start, req_end = byte_range
            if term_end_byte <= req_start or term_start_byte > req_end:
                continue

        layout = store.get_xorb_chunk_layout(term.xorb_hash)
        c_start = term.chunk_index_start
        c_end = term.chunk_index_end
        unpacked_len = term.unpacked_length

        if layout is not None:
            comp_ranges, uncomp_sizes = layout
            if c_end <= len(comp_ranges):
                if byte_range is not None:
                    req_start, req_end = byte_range
                    chunk_cursor = term_start_byte
                    sliced_c_start: Optional[int] = None
                    sliced_c_end = c_start
                    sliced_unpacked = 0
                    first_chunk_byte = term_start_byte
                    for c_idx in range(c_start, c_end):
                        c_len = uncomp_sizes[c_idx]
                        c_byte_start = chunk_cursor
                        c_byte_end = chunk_cursor + c_len
                        chunk_cursor = c_byte_end
                        if c_byte_end <= req_start:
                            continue
                        if c_byte_start > req_end:
                            break
                        if sliced_c_start is None:
                            sliced_c_start = c_idx
                            first_chunk_byte = c_byte_start
                        sliced_c_end = c_idx + 1
                        sliced_unpacked += c_len
                    if sliced_c_start is None:
                        continue
                    c_start = sliced_c_start
                    c_end = sliced_c_end
                    unpacked_len = sliced_unpacked
                    if not found_first:
                        offset_into_first = max(0, req_start - first_chunk_byte)
                        found_first = True

                sel = comp_ranges[c_start:c_end]
                if sel:
                    xorb_hex = hash_to_hex(term.xorb_hash)
                    url = f"{base}/xorbs/default/{xorb_hex}?{sign_transfer_url(secret, xorb_hex)}"
                    xorbs_out.setdefault(xorb_hex, []).append(
                        {
                            "url": url,
                            "ranges": [
                                {
                                    "chunks": {"start": c_start, "end": c_end},
                                    "bytes": {
                                        "start": sel[0][0],
                                        "end": sel[-1][1] - 1,
                                    },
                                }
                            ],
                        }
                    )
        elif byte_range is not None and not found_first:
            offset_into_first = max(0, byte_range[0] - term_start_byte)
            found_first = True

        terms_out.append(
            {
                "hash": hash_to_hex(term.xorb_hash),
                "range": {"start": c_start, "end": c_end},
                "unpacked_length": unpacked_len,
            }
        )

    return offset_into_first, terms_out, xorbs_out


def _xorbs_v2_to_fetch_info_v1(
    xorbs_v2: dict[str, list[dict]],
) -> dict[str, list[dict]]:
    fetch_info: dict[str, list[dict]] = {}
    for xorb_hex, entries in xorbs_v2.items():
        fetch_info[xorb_hex] = [
            {
                "url": e["url"],
                "url_range": {
                    "start": e["ranges"][0]["bytes"]["start"],
                    "end": e["ranges"][0]["bytes"]["end"],
                },
                "range": e["ranges"][0]["chunks"],
            }
            for e in entries
        ]
    return fetch_info


async def get_reconstruction_v2(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, READ)) is not None:
        return r
    file_hash = _parse_hash(request.match_info["file_id"])
    if file_hash is None:
        return _err("malformed file id", 400)
    info = _store(request).get_file_info(file_hash)
    if info is None:
        return _err("file not found", 404)
    byte_range, err_resp = _parse_byte_range(request, info.total_length)
    if err_resp is not None:
        return err_resp
    offset_into_first, terms, xorbs = await asyncio.to_thread(
        _build_reconstruction_plan, request, info, byte_range
    )
    return web.json_response(
        {
            "offset_into_first_range": offset_into_first,
            "terms": terms,
            "xorbs": xorbs,
        }
    )


async def get_reconstruction_v1(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, READ)) is not None:
        return r
    file_hash = _parse_hash(request.match_info["file_id"])
    if file_hash is None:
        return _err("malformed file id", 400)
    info = _store(request).get_file_info(file_hash)
    if info is None:
        return _err("file not found", 404)
    byte_range, err_resp = _parse_byte_range(request, info.total_length)
    if err_resp is not None:
        return err_resp
    offset_into_first, terms, xorbs = await asyncio.to_thread(
        _build_reconstruction_plan, request, info, byte_range
    )
    return web.json_response(
        {
            "offset_into_first_range": offset_into_first,
            "terms": terms,
            "fetch_info": _xorbs_v2_to_fetch_info_v1(xorbs),
        }
    )


async def post_reconstructions_batch(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, READ)) is not None:
        return r
    try:
        ids = await request.json()
    except Exception:
        return _err("expected JSON array of file ids", 400)
    if not isinstance(ids, list):
        return _err("expected JSON array of file ids", 400)
    store = _store(request)
    files: dict[str, list[dict]] = {}
    merged_fetch_info: dict[str, list[dict]] = {}
    for hex_id in ids:
        file_hash = _parse_hash(str(hex_id))
        if file_hash is None:
            continue
        info = store.get_file_info(file_hash)
        if info is not None:
            _offset, terms, xorbs = await asyncio.to_thread(
                _build_reconstruction_plan, request, info, None
            )
            files[hash_to_hex(file_hash)] = terms
            for xorb_hex, entries in _xorbs_v2_to_fetch_info_v1(xorbs).items():
                merged_fetch_info.setdefault(xorb_hex, []).extend(entries)
    return web.json_response({"files": files, "fetch_info": merged_fetch_info})


async def post_telemetry(request: web.Request) -> web.Response:
    """Public function."""
    if (r := _require(request, READ)) is not None:
        return r
    try:
        payload = await request.json()
    except Exception:
        return _err("invalid telemetry payload", 400)
    if not isinstance(payload, dict) or "time" not in payload or "event" not in payload:
        return _err("missing telemetry keys", 400)
    return web.json_response({"accepted": True})


def register_routes(app: web.Application) -> None:
    """Public function."""
    app.router.add_get("/v1/chunks/{prefix}/{hash}", get_chunk_dedup)
    app.router.add_post("/v1/xorbs/{prefix}/{hash}", post_xorb)
    app.router.add_head("/v1/xorbs/{prefix}/{hash}", head_xorb)
    app.router.add_get("/xorbs/{prefix}/{hash}", get_xorb_bytes)
    app.router.add_post("/v1/shards", post_shard_v1)
    app.router.add_post("/v2/shards", post_shard_v2)
    app.router.add_get("/v1/reconstructions/{file_id}", get_reconstruction_v1)
    app.router.add_get("/v2/reconstructions/{file_id}", get_reconstruction_v2)
    app.router.add_post("/v1/reconstructions", post_reconstructions_batch)
    app.router.add_post("/v1/telemetry", post_telemetry)
