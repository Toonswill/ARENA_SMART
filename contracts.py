"""ARENA contract register: upload, store and track signed agreements."""
import datetime as dt
import json
import re
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).with_name("arena_contracts")
REGISTER = ROOT / "register.json"
STATUSES = ["Not started", "Draft", "Sent", "Signed", "Expired or terminated"]

# (name, signed with, purpose, needed: "always", "if needed" or "per unit")
CONTRACTS = {
    "Gated apartments": [
        ("Master Space License", "Estate management company, board or property owner",
         "Right to install, run and access the carport solar; ARENA keeps ownership.", "always"),
        ("Bulk Energy Services Agreement", "Same party as the Space License",
         "Single invoice, 70/20/10 split, lock-in and buyout, O&M, local safety precedence.", "always"),
        ("EPC, Installation and Warranty", "EPC or installation contractor",
         "Workmanship warranty, equipment specifications, commissioning milestones.", "always"),
        ("Financing or Grant Agreement", "Investor or lender",
         "Pilot grant or loan, or debt for later blocks.", "always"),
        ("Resident Terms and Rebate Consent", "Each resident, accepted in the app",
         "Meter link, 20% rebate, relay scheduling consent, hardware ownership.", "per unit"),
    ],
    "Gated estates": [
        ("Lease-to-Own or Residential ESA", "Homeowner (registered owner)",
         "Payments, ARENA ownership until paid off, retrieval, buyout or transfer on sale.", "per unit"),
        ("EPC, Installation and Warranty", "EPC or installer",
         "Workmanship warranty, specifications, commissioning.", "always"),
        ("HOA Architectural Approval (NOC)", "Homeowners' association or estate board",
         "Roof panels, battery and router meet estate rules.", "if needed"),
        ("Landlord Consent", "Property owner, where the occupant is a tenant",
         "Permission to mount equipment and access it.", "if needed"),
        ("App Onboarding Terms", "Homeowner, accepted in the app",
         "Monitoring and alerts.", "per unit"),
    ],
}


def safe(text):
    """Make user text usable as a file or folder name."""
    return re.sub(r"[^A-Za-z0-9 _.-]", "_", text).strip(" .")[:80]


def load():
    try:
        return json.loads(REGISTER.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def render(segment):
    st.title(f"ARENA contracts: {segment.lower()}")
    st.caption("Stored in the arena_contracts folder on this computer. There is no "
               "login or encryption, so keep access to this app restricted.")
    register = load()                      # a damaged file raises, never overwritten
    clients = register.setdefault(segment, {})

    pick = st.selectbox("Estate or client", ["+ New client", *clients],
                        key=f"client_{segment}")
    if pick == "+ New client":
        name = safe(st.text_input("New estate or client name", key=f"new_{segment}"))
        def add_client():                  # runs before the page redraws
            clients.setdefault(name, {})
            ROOT.mkdir(exist_ok=True)
            REGISTER.write_text(json.dumps(register, indent=1), encoding="utf-8")
            st.session_state[f"client_{segment}"] = name

        st.button("Add client", disabled=not name, on_click=add_client)
        return

    records = clients[pick]
    table = [{"Contract": n, "Signed with": who, "Needed": need,
              "Status": records.get(n, {}).get("status", STATUSES[0]),
              "Expires": records.get(n, {}).get("expires", ""),
              "Files": len(list((ROOT / segment / pick / safe(n)).glob("*")))}
             for n, who, _, need in CONTRACTS[segment]]
    st.dataframe(pd.DataFrame(table), hide_index=True)

    today = dt.date.today()
    for r in table:
        if r["Expires"] and r["Status"] == "Signed":
            left = (dt.date.fromisoformat(r["Expires"]) - today).days
            if left <= 90:
                st.warning(f"{r['Contract']}: " + (f"expires in {left} days."
                           if left >= 0 else "past its expiry date."))

    title = st.selectbox("Open a contract", [c[0] for c in CONTRACTS[segment]],
                         key=f"open_{segment}")
    _, who, purpose, need = next(c for c in CONTRACTS[segment] if c[0] == title)
    st.write(f"**Signed with:** {who}. {purpose}")
    folder = ROOT / segment / pick / safe(title)
    record = records.get(title, {})
    key = f"{segment}_{pick}_{title}"

    if st.session_state.pop("saved", False):
        st.success("Saved.")
    with st.form(key, clear_on_submit=True):
        status = st.selectbox("Status", STATUSES,
                              index=STATUSES.index(record.get("status", STATUSES[0])))
        signed = st.date_input("Date signed", value=(
            dt.date.fromisoformat(record["signed"]) if record.get("signed") else None))
        expires = st.date_input("Expiry date", value=(
            dt.date.fromisoformat(record["expires"]) if record.get("expires") else None),
            max_value=today + dt.timedelta(days=365 * 40))
        unit = st.text_input("Unit or house number") if need == "per unit" else ""
        files = st.file_uploader("Upload PDF, Word or scan", accept_multiple_files=True,
                                 type=["pdf", "docx", "png", "jpg", "jpeg"])
        if st.form_submit_button("Save"):
            if files and need == "per unit" and not safe(unit):
                st.error("Enter the unit or house number for these files.")
            else:
                folder.mkdir(parents=True, exist_ok=True)
                for f in files:
                    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                    prefix = f"{safe(unit)}__" if unit else ""
                    (folder / f"{prefix}{stamp}_{safe(f.name)}").write_bytes(f.getvalue())
                records[title] = {"status": status,
                                  "signed": signed.isoformat() if signed else "",
                                  "expires": expires.isoformat() if expires else ""}
                REGISTER.write_text(json.dumps(register, indent=1), encoding="utf-8")
                st.session_state.saved = True
                st.rerun()           # refresh the summary table

    for path in sorted(folder.glob("*")):
        st.download_button(f"Download {path.name}", path.read_bytes(), path.name,
                           key=str(path))