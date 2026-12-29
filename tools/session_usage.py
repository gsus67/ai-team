#!/usr/bin/env python3
"""Read Codex or Antigravity quota without starting a model."""

import sys
sys.dont_write_bytecode = True  # SwayShell revokes a module whose folder gains any file
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import context_run
import harness
import native_antigravity
import native_plugins
from i18n import tr


HANDOFF_WINDOWS = {"fiveHour": (300, 95), "weekly": (10080, 98)}
GEMINI_WINDOWS = {"Gemini Models · 5h": 300, "Gemini Models · Weekly (7-day)": 10080}


def codex_bucket(response):
    buckets = response.get("rateLimitsByLimitId") or {}
    return buckets.get("codex") or response.get("rateLimits") or {}


def five_hour_window(response):
    bucket = codex_bucket(response)
    for name in ("primary", "secondary"):
        window = bucket.get(name)
        if not isinstance(window, dict) or window.get("windowDurationMins") != 300:
            continue
        used = window.get("usedPercent")
        if type(used) not in (int, float) or not 0 <= used <= 100:
            raise ValueError("El proveedor no devolvió un porcentaje de cuota válido.")
        return {"windowDurationMins": 300, "usedPercent": used,
                "remainingPercent": round(100 - used, 2), "resetsAt": window.get("resetsAt"),
                "handoffRequired": used >= 90}
    raise ValueError("El proveedor no confirmó una ventana de cuota de cinco horas.")


def continuation_availability(response, window):
    bucket = codex_bucket(response)
    blocked=[window] if window["handoffRequired"] else []
    for key in ("primary","secondary"):
        value=bucket.get(key)
        if isinstance(value,dict) and type(value.get("usedPercent")) in (int,float) and value["usedPercent"]>=100:
            blocked.append(value)
    resets=[value.get("resetsAt") for value in blocked]
    known=all(type(value) in (int,float) for value in resets)
    return {"availableForContinuation":not blocked,
            "continuationResetsAt":max(resets) if resets and known else None}


def handoff_reading(rows):
    windows = {}
    for name, (minutes, threshold) in HANDOFF_WINDOWS.items():
        matches = [row for row in rows if row.get("windowDurationMins") == minutes]
        if len(matches) != 1:
            raise ValueError(tr('El proveedor no confirmó las ventanas de cuota de 5 h y semanal.'))
        window = matches[0]
        used = window.get("usedPercent")
        if type(used) not in (int, float) or not 0 <= used <= 100:
            raise ValueError("El proveedor no devolvió un porcentaje de cuota válido.")
        windows[name] = {"windowDurationMins": minutes, "usedPercent": used,
                         "remainingPercent": round(100 - used, 10), "resetsAt": window.get("resetsAt"),
                         "handoffRequired": used >= threshold}
    handoff = any(window["handoffRequired"] for window in windows.values())
    return {"windows": windows, "handoffRequired": handoff, "availableForContinuation": not handoff}


def antigravity_reading(inventory):
    tool = harness.agent_tool("antigravity", inventory)
    if tool["installation"] != "installed":
        raise ValueError(tr('La CLI Antigravity no está disponible.'))
    rows = native_antigravity.fetch_usage(tool["binary"])
    # The TSV reports remaining percent. fetch_usage already converted it to the fraction used.
    return handoff_reading([
        {"windowDurationMins": GEMINI_WINDOWS[row["label"]], "usedPercent": round(row["percent"] * 100, 10),
         "resetsAt": row["resetsAt"] or None}
        for row in rows if row["label"] in GEMINI_WINDOWS
    ])


def task_tokens(before, after):
    """Per-task token delta from two private snapshots; never touches quota, auth or models."""
    try:
        delta = context_run.token_delta(*(json.loads(Path(path).read_text()) for path in (before, after)))
    except (OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 1
    # Cost is reported only when a CLI delivers it; the snapshots carry no cost.
    print(json.dumps({"ok": True, "tokens": delta, "cost": None}))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("current", "codex", "codex-2", "antigravity"), default="current")
    parser.add_argument("--for-handoff", action="store_true", help=tr('Consultar la cuota para el relevo entre programadores'))
    parser.add_argument("--task-tokens", action="store_true", help="Compare two token snapshots instead of reading quota")
    parser.add_argument("--before")
    parser.add_argument("--after")
    args = parser.parse_args()
    if args.task_tokens:
        if not (args.before and args.after):
            parser.error("--task-tokens requires --before and --after")
        return task_tokens(args.before, args.after)
    if args.profile in ("codex", "codex-2"):
        os.environ["CODEX_HOME"] = str(Path.home() / (".codex" if args.profile == "codex" else ".codex-2"))
    try:
        inventory, _ = harness.mise_inventory()
        if args.profile == "antigravity":
            reading = antigravity_reading(inventory)
            profile_home = native_antigravity.home()
        else:
            tool = harness.detect_tool("codex", inventory)
            if tool["installation"] != "installed":
                raise ValueError("No se encontró una CLI de Codex instalada.")
            response = native_plugins.codex_request(tool["binary"], "account/rateLimits/read", {})
            if args.for_handoff:
                reading = handoff_reading([row for row in codex_bucket(response).values() if isinstance(row, dict)])
            else:
                window = five_hour_window(response)
                reading = {**window, **continuation_availability(response, window)}
            profile_home = native_plugins.agent_home("codex")
        print(json.dumps({"ok": True, "profileHome": str(profile_home),
                          "observedAt": datetime.now(timezone.utc).isoformat(), **reading}))
        return 0
    except (native_plugins.PluginError, OSError, ValueError, TypeError, AttributeError) as error:
        print(json.dumps({"ok": False, "error": str(error), "handoffRequired": None}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
