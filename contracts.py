"""ARENA master contract templates for investor and legal review."""
import datetime as dt
import io
import json
import re
import zipfile
import hmac
from pathlib import Path

import mammoth
import pandas as pd
import pypdfium2 as pdfium
import streamlit as st

ROOT = Path(__file__).with_name("arena_templates")
LOG = ROOT / "review_log.json"
STATUSES = ["Draft", "Ready for review", "With investor", "With legal team",
            "Changes requested", "Approved"]
TEMPLATES = {
    "Gated apartments": [
        "Master Space License (Roof or Carport Lease)",
        "Bulk Energy Services Agreement",
        "Resident Terms and Rebate Consent",
        "EPC, Installation and Warranty Agreement",
        "Project Financing or Grant Agreement"],
    "Gated estates": [
        "Lease-to-Own Agreement (or Residential ESA)",
        "HOA Architectural Approval (NOC)",
        "Landlord Consent Form",
        "EPC, Installation and Warranty Agreement",
        "App Onboarding Terms"],
}


def safe(text):
    return re.sub(r"[^A-Za-z0-9 _.()-]", "_", text).strip(" .")[:90]


def versions(segment, title):
    """Oldest first: files are named v001_..., v002_..."""
    return sorted((ROOT / segment / safe(title)).glob("v*"),
                  key=lambda p: int(re.match(r"v(\d+)", p.name).group(1)))


ACCESS = Path(__file__).with_name("arena_access.json")


def number_of(path):
    return int(re.match(r"v(\d+)", path.name).group(1))


def latest_number(segment, title):
    return max((number_of(p) for p in versions(segment, title)), default=0)


def view_button(path):
    """Open or close the on-screen viewer."""
    key = f"view_{path}"
    is_open = st.session_state.get(key, False)
    st.button("Close document" if is_open else "View document", key=f"btn_{path}",
              type="primary",
              on_click=lambda: st.session_state.update({key: not is_open}))
    if is_open:
        show(path)


def show(path):
    """Display a template on the page."""
    with st.container(height=700, border=True):
        if path.suffix.lower() == ".pdf":
            pdf = pdfium.PdfDocument(path.read_bytes())
            for i in range(len(pdf)):
                st.image(pdf[i].render(scale=1.6).to_pil(), caption=f"Page {i + 1}")
            pdf.close()
        else:
            with path.open("rb") as f:
                st.html(mammoth.convert_to_html(f).value)


def same(a, b):
    return hmac.compare_digest(str(a).encode(), str(b).encode())


def access_gate():
    """Review links see templates only; everyone else needs the owner password."""
    access = json.loads(ACCESS.read_text(encoding="utf-8")) if ACCESS.exists() else {}
    password = access.get("owner_password", "")
    given = st.query_params.get("review")
    if given is not None:
        code = access.get("review_code", "")
        if password and code and same(given, code):
            review_page()
        else:
            st.error("This review link is not valid.")
        st.stop()
    if password and not st.session_state.get("owner"):
        typed = st.text_input("Password", type="password")
        if typed and same(typed, password):
            st.session_state.owner = True
            st.rerun()
        if typed:
            st.error("Wrong password.")
        st.stop()


def review_page():
    st.title("ARENA contract review")
    st.caption("Master templates, not signed contracts.")
    segment = st.selectbox("Customer type", list(TEMPLATES))
    ready = [t for t in TEMPLATES[segment] if versions(segment, t)]
    if not ready:
        st.info("No templates have been uploaded here yet.")
        return
    title = st.selectbox("Template", ready)
    path = versions(segment, title)[-1]
    number = number_of(path)
    st.write(f"Version {number}")
    view_button(path)

    with st.form(f"review_{segment}_{title}", clear_on_submit=True):
        name = st.text_input("Your name")
        comment = st.text_area("Comment or requested change (quote the clause number)")
        if st.form_submit_button("Send comment"):
            if not (name.strip() and comment.strip()):
                st.error("Enter your name and a comment.")
            else:
                log = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else {}
                item = log.setdefault(segment, {}).setdefault(
                    title, {"status": "Draft", "comments": []})
                item["comments"].append({
                    "Date": dt.date.today().isoformat(), "By": name.strip()[:60],
                    "Version": number, "Comment": comment.strip()[:4000],
                    "shared": True})
                LOG.write_text(json.dumps(log, indent=1), encoding="utf-8")
                st.success("Comment sent.")

    # Reviewers see review comments only, never the owner's internal notes
    log = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else {}
    shared = [{k: v for k, v in c.items() if k != "shared"}
              for c in log.get(segment, {}).get(title, {}).get("comments", [])
              if c.get("shared")]
    if shared:
        st.subheader("Review comments")
        st.dataframe(pd.DataFrame(shared), hide_index=True)


def render(segment):
    st.title(f"ARENA master contract templates: {segment.lower()}")
    st.caption("Templates for review, not signed client contracts.")
    try:
        log = json.loads(LOG.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log = {}
    records = log.setdefault(segment, {})
    titles = TEMPLATES[segment]

    def record(title):
        return records.setdefault(title, {"status": "Draft", "comments": []})

    st.dataframe(pd.DataFrame([{
        "Template": t,
        "Version": latest_number(segment, t) or "Not uploaded",
        "Status": record(t)["status"],
        "Comments": len(record(t)["comments"])} for t in titles]).astype(str),
        hide_index=True)

    # One ZIP with the latest version of everything, to send to reviewers
    latest = [versions(segment, t)[-1] for t in titles if versions(segment, t)]
    if latest:
        pack = io.BytesIO()
        with zipfile.ZipFile(pack, "w") as z:
            for path in latest:
                z.write(path, f"{path.parent.name}/{path.name}")
            z.writestr("review_status.txt", "\n".join(
                f"{t}: {record(t)['status']}" for t in titles))
        st.download_button(f"Download review pack ({len(latest)} templates)",
                           pack.getvalue(), "arena_review_pack.zip", "application/zip")

    title = st.selectbox("Open a template", titles, key=f"open_{segment}")
    item = record(title)
    if st.session_state.pop("saved", False):
        st.success("Saved.")

    with st.form(f"{segment}_{title}", clear_on_submit=True):
        upload = st.file_uploader("Upload a new version (Word or PDF)",
                                  type=["docx", "pdf"])
        status = st.selectbox("Review status", STATUSES,
                              index=STATUSES.index(item["status"]))
        reviewer = st.text_input("Your name")
        comment = st.text_area("Comment or requested change")
        if st.form_submit_button("Save"):
            if upload:
                folder = ROOT / segment / safe(title)
                folder.mkdir(parents=True, exist_ok=True)
                number = latest_number(segment, title) + 1
                (folder / f"v{number:03d}_{safe(upload.name)}").write_bytes(upload.getvalue())
                # A new version has not been approved yet
                if status == "Approved":
                    status = "Ready for review"
            item["status"] = status
            if comment.strip():
                item["comments"].append({
                    "Date": dt.date.today().isoformat(),
                    "By": reviewer.strip() or "Not named",
                    "Version": latest_number(segment, title),
                    "Comment": comment.strip()})
            ROOT.mkdir(exist_ok=True)
            LOG.write_text(json.dumps(log, indent=1), encoding="utf-8")
            st.session_state.saved = True
            st.rerun()

    files = versions(segment, title)
    if files:
        shown = st.selectbox("Read version", files[::-1], format_func=lambda p: p.name)
        view_button(shown)
    for path in reversed(versions(segment, title)):
        st.download_button(f"Download {path.name}", path.read_bytes(), path.name,
                           key=str(path))
    if len(files) > 1:
        with st.expander("Delete old versions"):
            old = st.multiselect("Versions to delete (the latest is kept)",
                                 files[:-1], format_func=lambda p: p.name,
                                 key=f"del_{segment}_{title}")
            sure = st.checkbox("I understand this cannot be undone",
                               key=f"sure_{segment}_{title}_{len(files)}")
            if st.button("Delete selected", disabled=not (old and sure)):
                for p in old:
                    p.unlink(missing_ok=True)
                st.rerun()

    if item["comments"]:
        st.subheader("Review comments")
        st.dataframe(pd.DataFrame(item["comments"]), hide_index=True)