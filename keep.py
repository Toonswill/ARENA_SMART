"""Remembers inputs between sessions in arena_settings.json."""
import inspect
import json
import time
from pathlib import Path

import pandas as pd
import streamlit as st

FILE = Path(__file__).with_name("arena_settings.json")


def begin():
    """Call once at the top of every run."""
    ss = st.session_state
    if "_now" not in ss:
        try:
            ss._now = json.loads(FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            ss._now = {}
        except ValueError:
            st.warning("The saved settings file is damaged; using defaults.")
            ss._now = {}
        ss._base, ss._seen = dict(ss._now), set()
    # A widget that was off screen is rebuilt from its latest saved value
    for name, value in ss._now.items():
        if name not in ss._seen:
            ss._base[name] = value
    ss._seen = set()


def save(text):
    """Write the file. Windows can lock it briefly (antivirus, sync tools)."""
    for attempt in range(5):
        try:
            FILE.write_text(text, encoding="utf-8")
            return True
        except OSError:
            time.sleep(0.1 * (attempt + 1))
    return False


def put(name, value):
    ss = st.session_state
    ss._seen.add(name)
    if name not in ss._now or ss._now[name] != value:
        ss._now[name] = value
        ss._unsaved = True
    # A failed save is tried again at the next widget or the next run
    if ss.get("_unsaved"):
        if save(json.dumps(ss._now, indent=1)):
            ss._unsaved = False
            ss._warned = False
        elif not ss.get("_warned"):
            ss._warned = True
            st.warning(f"Could not save to {FILE}. Check that it is not read-only "
                       "or open in another program. The app keeps running.")


def get(name):
    return st.session_state._now.get(name)


def w(widget, *args, **kwargs):
    """Draw a widget, starting from the saved value, and save what it returns."""
    call = inspect.signature(widget).bind(*args, **kwargs)
    a, kind = call.arguments, widget.__name__
    name = a.get("key") or a["label"]
    if name in st.session_state._base:
        old = st.session_state._base[name]
        if kind == "number_input":
            old = type(a["value"])(old)
            if a["min_value"] <= old <= a["max_value"]:
                a["value"] = old
        elif kind == "checkbox":
            a["value"] = old
        elif kind == "selectbox" and old in a["options"]:
            a["index"] = list(a["options"]).index(old)
        elif kind == "multiselect":
            a["default"] = [o for o in old if o in a["options"]]
        elif kind == "data_editor" and old["columns"] == list(a["data"].columns):
            a["data"] = pd.DataFrame(**old).astype(a["data"].dtypes.to_dict(),
                                                   errors="ignore")
            if old["index"] == list(range(len(old["index"]))):
                a["data"] = a["data"].reset_index(drop=True)
    result = widget(*call.args, **call.kwargs)
    if kind == "data_editor":
        put(name, json.loads(result.to_json(orient="split")))
    else:
        put(name, result)
    return result