import streamlit as st
import geopandas as gpd
import pandas as pd
import numpy as np
import networkx as nx
import matplotlib.pyplot as plt
import matplotlib.lines as mlines
from scipy.spatial.distance import pdist, squareform
from pathlib import Path
import tempfile
import os

st.set_page_config(page_title="DC Meshgrid & Energy Router Planner", layout="wide")

BASE_DIR = Path(__file__).resolve().parent
ESTATES_DIR = BASE_DIR / "estates"
ESTATES_DIR.mkdir(exist_ok=True)


def discover_local_estates(folder: Path) -> dict:
    """Scan the estates folder for all .geojson files and return {Display Name: file_path}."""
    estates = {}
    for file_path in sorted(folder.glob("*.geojson")):
        clean_name = (
            file_path.stem.replace("_", " ")
            .replace("`", "'")
            .title()
        )
        estates[clean_name] = str(file_path)
    return estates


def compute_irr(cashflows):
    roots = np.roots(cashflows)
    real_pos = [r.real for r in roots if np.isreal(r) and r.real > 0]
    if not real_pos:
        return np.nan
    best_x = min(real_pos, key=lambda x: abs(x - 1.0))
    return (best_x - 1.0) * 100.0


def compute_adequacy_metrics(load_kw: np.ndarray, grid_backup_kw: np.ndarray, dt_h: float = 0.25) -> dict:
    """
    Computes Energy Index of Reliability (EIR), Expected Energy Not Served (EENS),
    and Loss of Load Probability (LOLP) from the 24-hour nodal dispatch arrays.
    """
    total_demand_kwh = float(np.sum(load_kw) * dt_h)
    eens_kwh = float(np.sum(grid_backup_kw) * dt_h)
    eir_pct = max(0.0, (1.0 - (eens_kwh / total_demand_kwh)) * 100.0) if total_demand_kwh > 0 else 100.0

    unserved_steps = int(np.sum(np.sum(grid_backup_kw, axis=0) > 0.01))
    total_steps = load_kw.shape[1]
    lolp_pct = (unserved_steps / total_steps) * 100.0
    outage_hrs = unserved_steps * dt_h

    return {
        "eir_pct": round(eir_pct, 3),
        "eens_kwh": round(eens_kwh, 2),
        "lolp_pct": round(lolp_pct, 2),
        "outage_hrs": round(outage_hrs, 2),
    }


def run_n1_contingency_analysis(
    G_ring: nx.Graph,
    peak_p2p_kw: dict,
    v_nom: float = 380.0,
    max_vdrop_pct: float = 5.0,
    area_mm2: float = 2.5,
) -> pd.DataFrame:
    """
    Evaluates DC bus voltage spread across all nodes in intact mode and under
    every single-line (N-1) cable outage on the closed DC ring.
    """
    rho_cu = 0.0175
    nodes = list(G_ring.nodes())
    n = len(nodes)
    idx_map = {node: i for i, node in enumerate(nodes)}

    i_inj = np.array([(peak_p2p_kw.get(node, 0.0) * 1000.0) / v_nom for node in nodes])
    scenarios = [("Intact Ring", None)] + [(f"Outage: H{u+1:02d}–H{v+1:02d}", (u, v)) for u, v in G_ring.edges()]
    results = []

    for label, cut_edge in scenarios:
        G_sub = G_ring.copy()
        if cut_edge is not None:
            G_sub.remove_edge(*cut_edge)

        is_connected = nx.is_connected(G_sub)
        G_bus = np.zeros((n, n))

        for u, v, data in G_sub.edges(data=True):
            length_m = data.get("length_m", data.get("weight", 30.0))
            r_loop = (2.0 * rho_cu * length_m) / area_mm2
            g_line = 1.0 / r_loop
            iu, iv = idx_map[u], idx_map[v]
            G_bus[iu, iu] += g_line
            G_bus[iv, iv] += g_line
            G_bus[iu, iv] -= g_line
            G_bus[iv, iu] -= g_line

        G_reduced = G_bus[1:, 1:]
        if not is_connected or n < 2 or np.linalg.cond(G_reduced) > 1e12:
            results.append({
                "Scenario": label,
                "Connected": is_connected,
                "Min Voltage (V)": np.nan,
                "Max Voltage (V)": np.nan,
                "Max V-Drop (%)": np.nan,
                "Status": "FAIL (Islanded)",
            })
            continue

        dv_reduced = np.linalg.solve(G_reduced, i_inj[1:])
        v_nodes = v_nom + np.concatenate([[0.0], dv_reduced])
        v_nodes = v_nodes - (np.mean(v_nodes) - v_nom)

        max_vdrop = (np.max(np.abs(v_nodes - v_nom)) / v_nom) * 100.0
        status = "PASS" if max_vdrop <= max_vdrop_pct else "FAIL (>5% V-Drop)"

        results.append({
            "Scenario": label,
            "Connected": True,
            "Min Voltage (V)": round(float(np.min(v_nodes)), 2),
            "Max Voltage (V)": round(float(np.max(v_nodes)), 2),
            "Max V-Drop (%)": round(float(max_vdrop), 2),
            "Status": status,
        })

    return pd.DataFrame(results)


@st.cache_data
def run_estate_simulation(
    geojson_path,
    estate_name,
    pv_kwp,
    batt_kwh,
    dc_bus_v,
    cable_mm2,
    kplc_tariff_kes,
    retail_discount_pct,
    fixed_cap_kes_mo,
    anchor_kwh_day,
    lease_years,
    pv_usd_kwp,
    inv_usd,
    batt_usd_kwh,
    router_usd_hh,
    cable_usd_m,
    maint_pct,
    insur_pct,
    scada_kes_hh_mo,
    repl_yr,
    repl_pct,
):
    raw = gpd.read_file(geojson_path)
    buildings = raw[raw.geometry.type.isin(["Polygon", "MultiPolygon"])].copy()
    if "building" in buildings.columns:
        buildings = buildings[buildings["building"].notna()].copy()

    houses = buildings.to_crs(buildings.estimate_utm_crs()).reset_index(drop=True)
    n_houses = len(houses)
    houses["house_id"] = [f"H{i+1:02d}" for i in range(n_houses)]

    centroids = houses.geometry.centroid
    coords_m = np.column_stack([centroids.x, centroids.y])
    dist_matrix = squareform(pdist(coords_m))

    houses["nearest_neighbor_m"] = np.round([np.delete(dist_matrix[i], i).min() for i in range(n_houses)], 1)
    houses["roof_area_m2"] = houses.geometry.area.round(1)

    # Build MST + N-1 closed ring
    G = nx.from_numpy_array(dist_matrix)
    mst = nx.minimum_spanning_tree(G, weight="weight")
    ring_graph = mst.copy()

    leaves = [n for n, d in mst.degree() if d == 1]
    used = set()
    for i in range(len(leaves)):
        for j in range(i + 1, len(leaves)):
            u, v = leaves[i], leaves[j]
            if u in used or v in used:
                continue
            d_uv = dist_matrix[u, v]
            if 18.0 <= d_uv <= 42.0 and not ring_graph.has_edge(u, v):
                if nx.shortest_path_length(mst, u, v, weight="weight") > 80.0:
                    ring_graph.add_edge(u, v, weight=d_uv, is_redundancy_tie=True)
                    used.update([u, v])

    ring_m = sum(d["weight"] for _, _, d in ring_graph.edges(data=True))

    # 24-hour nodal DC droop simulation
    np.random.seed(42)
    rho_cu = 0.0175
    dt_h = 0.25
    steps = 96
    hours = np.arange(steps) * dt_h

    G_bus = np.zeros((n_houses, n_houses))
    for u, v, data in ring_graph.edges(data=True):
        r_line = (2 * rho_cu * data["weight"]) / cable_mm2
        g_line = 1.0 / r_line
        G_bus[u, u] += g_line
        G_bus[v, v] += g_line
        G_bus[u, v] -= g_line
        G_bus[v, u] -= g_line

    solar_irr = np.maximum(0, np.sin(np.pi * (hours - 6.25) / 12.25)) ** 1.35
    cloud_dip = 1.0 - 0.18 * np.exp(-((hours - 14.5) / 1.2) ** 2)
    pv_gen_kw = np.outer(np.full(n_houses, pv_kwp) * 0.78, solar_irr * cloud_dip)

    load_kw = np.zeros((n_houses, steps))
    for i in range(n_houses):
        base = np.random.uniform(0.25, 0.55)
        morn = np.random.uniform(0.8, 2.2) * np.exp(-((hours - np.random.uniform(6.5, 8.0)) / 0.9) ** 2)
        day = np.random.uniform(0.2, 1.8) * np.exp(-((hours - np.random.uniform(12.0, 14.5)) / 1.8) ** 2)
        eve = np.random.uniform(1.5, 3.6) * np.exp(-((hours - np.random.uniform(19.0, 21.0)) / 1.4) ** 2)
        load_kw[i] = base + morn + day + eve

    soc = np.random.uniform(0.30, 0.75, size=n_houses)
    soc[0] = 0.22
    soc[-1] = 0.85

    g_droop = np.full(n_houses, 0.85)
    soc_hist = np.zeros((n_houses, steps))
    v_bus_hist = np.zeros((n_houses, steps))
    p_share_hist = np.zeros((n_houses, steps))
    grid_backup_hist = np.zeros((n_houses, steps))

    for t in range(steps):
        soc_hist[:, t] = soc
        net_kw = pv_gen_kw[:, t] - load_kw[:, t]
        max_chg = np.minimum(5.0, ((0.95 - soc) * batt_kwh) / (dt_h * 0.95))
        max_dis = np.minimum(5.0, ((soc - 0.15) * batt_kwh * 0.95) / dt_h)

        v_ref = np.clip(dc_bus_v + 14.0 * (soc - 0.55) + 4.0 * np.tanh(net_kw / 3.0), dc_bus_v - 12.0, dc_bus_v + 12.0)
        v_nodes = np.linalg.solve(G_bus + np.diag(g_droop), g_droop * v_ref)
        p_bus_kw = np.clip((v_nodes * g_droop * (v_ref - v_nodes)) / 1000.0, -4.0, 4.0)
        p_batt_req = net_kw - p_bus_kw

        for i in range(n_houses):
            if p_batt_req[i] >= 0:
                p_chg = min(p_batt_req[i], max_chg[i])
                soc[i] += (p_chg * 0.95 * dt_h) / batt_kwh
            else:
                needed = -p_batt_req[i]
                p_dis = min(needed, max_dis[i])
                grid_backup_hist[i, t] = max(0.0, needed - p_dis)
                soc[i] -= (p_dis / 0.95 * dt_h) / batt_kwh

        soc = np.clip(soc, 0.15, 0.95)
        v_bus_hist[:, t] = v_nodes
        p_share_hist[:, t] = p_bus_kw

    # Reliability & N-1 Contingency Evaluation
    adequacy = compute_adequacy_metrics(load_kw, grid_backup_hist, dt_h=dt_h)

    peak_step = int(np.argmax(np.sum(np.abs(p_share_hist), axis=0)))
    peak_p2p_kw = {i: float(p_share_hist[i, peak_step]) for i in range(n_houses)}
    mean_inj = np.mean(list(peak_p2p_kw.values()))
    peak_p2p_kw = {k: v - mean_inj for k, v in peak_p2p_kw.items()}

    n1_df = run_n1_contingency_analysis(
        ring_graph,
        peak_p2p_kw=peak_p2p_kw,
        v_nom=dc_bus_v,
        max_vdrop_pct=5.0,
        area_mm2=cable_mm2,
    )
    n1_all_pass = bool((n1_df["Status"] == "PASS").all())
    n1_worst_vdrop = round(float(n1_df["Max V-Drop (%)"].max()), 2) if n1_df["Max V-Drop (%)"].notna().any() else np.nan
    n1_pass_count = int((n1_df["Status"] == "PASS").sum())
    n1_total_count = len(n1_df)

    # Financials (Lease-to-Own SPV)
    usd_to_kes = 129.0
    pv_cost = pv_kwp * n_houses * pv_usd_kwp
    inv_cost = pv_kwp * n_houses * inv_usd
    batt_cost = batt_kwh * n_houses * batt_usd_kwh
    router_cost = n_houses * router_usd_hh
    cable_cost = ring_m * cable_usd_m
    capex_usd = pv_cost + inv_cost + batt_cost + router_cost + cable_cost
    capex_kes = capex_usd * usd_to_kes

    grid_backup_daily = float(np.sum(grid_backup_hist) * dt_h)
    total_load_daily = 12.0 * n_houses
    displaced_daily = max(0.0, total_load_daily - grid_backup_daily)
    self_suff_pct = (displaced_daily / total_load_daily) * 100.0

    annual_res_kwh = displaced_daily * 365.0 * 0.92
    annual_anchor_kwh = anchor_kwh_day * 365.0 * 0.92
    retail_tariff = kplc_tariff_kes * (1 - retail_discount_pct / 100.0)

    # Homeowner Economics (per household, Year 1 & 15-Year)
    hh_monthly_kwh = (annual_res_kwh / n_houses) / 12.0
    hh_kplc_mo_kes = hh_monthly_kwh * kplc_tariff_kes
    hh_spv_lease_mo_kes = (hh_monthly_kwh * retail_tariff) + fixed_cap_kes_mo
    hh_net_savings_mo_kes = hh_kplc_mo_kes - hh_spv_lease_mo_kes
    hh_net_savings_pct = (hh_net_savings_mo_kes / hh_kplc_mo_kes * 100.0) if hh_kplc_mo_kes > 0 else 0.0
    hh_post_transfer_mo_kes = 1800.0

    hh_15yr_savings_kes = 0.0
    for yr in range(1, 16):
        esc = (1.04) ** (yr - 1)
        kplc_yr_bill = hh_kplc_mo_kes * 12.0 * esc
        spv_yr_bill = (hh_spv_lease_mo_kes * 12.0 * esc) if yr <= lease_years else (hh_post_transfer_mo_kes * 12.0 * esc)
        hh_15yr_savings_kes += (kplc_yr_bill - spv_yr_bill)

    # Itemized Year-1 OPEX (KES)
    yr1_maint_kes = capex_kes * (maint_pct / 100.0)
    yr1_insur_kes = capex_kes * (insur_pct / 100.0)
    yr1_scada_kes = n_houses * scada_kes_hh_mo * 12.0
    yr1_opex_kes = yr1_maint_kes + yr1_insur_kes + yr1_scada_kes
    repl_base_kes = (batt_cost + router_cost) * usd_to_kes * (repl_pct / 100.0)

    cashflows = [-capex_kes]
    cum_cf = -capex_kes
    payback_yr = None
    for yr in range(1, 16):
        esc = (1.04) ** (yr - 1)
        om = yr1_opex_kes * esc
        if yr == repl_yr and repl_pct > 0:
            om += repl_base_kes * esc

        if yr <= lease_years:
            rev = (annual_res_kwh * retail_tariff * esc) + (n_houses * fixed_cap_kes_mo * 12 * esc) + (annual_anchor_kwh * 25.0 * esc)
        else:
            rev = (n_houses * 1800.0 * 12 * esc) + (annual_anchor_kwh * 25.0 * esc * 0.5)
        net_cf = rev - om
        cashflows.append(net_cf)
        prev = cum_cf
        cum_cf += net_cf
        if payback_yr is None and cum_cf >= 0:
            payback_yr = round((yr - 1) + abs(prev) / net_cf, 1)

    irr_pct = compute_irr(cashflows)
    p2p_shared_kwh = float(np.sum(np.maximum(0, p_share_hist)) * dt_h)

    return {
        "estate_name": estate_name,
        "houses": houses,
        "coords_m": coords_m,
        "ring_graph": ring_graph,
        "ring_m": round(ring_m, 1),
        "n_houses": n_houses,
        "self_suff_pct": round(self_suff_pct, 1),
        "p2p_shared_kwh": round(p2p_shared_kwh, 1),
        "eir_pct": adequacy["eir_pct"],
        "eens_kwh": adequacy["eens_kwh"],
        "lolp_pct": adequacy["lolp_pct"],
        "outage_hrs": adequacy["outage_hrs"],
        "n1_df": n1_df,
        "n1_all_pass": n1_all_pass,
        "n1_worst_vdrop": n1_worst_vdrop,
        "n1_pass_summary": f"{n1_pass_count}/{n1_total_count} PASS",
        "capex_usd": round(capex_usd),
        "capex_per_hh_usd": round(capex_usd / n_houses),
        "yr1_opex_usd": round(yr1_opex_kes / usd_to_kes),
        "hh_monthly_kwh": round(hh_monthly_kwh, 1),
        "hh_kplc_mo_kes": round(hh_kplc_mo_kes),
        "hh_spv_lease_mo_kes": round(hh_spv_lease_mo_kes),
        "hh_net_savings_mo_kes": round(hh_net_savings_mo_kes),
        "hh_net_savings_pct": round(hh_net_savings_pct, 1),
        "hh_post_transfer_mo_kes": round(hh_post_transfer_mo_kes),
        "hh_15yr_savings_kes": round(hh_15yr_savings_kes),
        "opex_breakdown_usd": {
            "Preventive Maint.": yr1_maint_kes / usd_to_kes,
            "Asset Insurance": yr1_insur_kes / usd_to_kes,
            "SCADA & Billing": yr1_scada_kes / usd_to_kes,
            f"Yr {repl_yr} Reserve": repl_base_kes / usd_to_kes,
        },
        "cost_breakdown": {
            "Solar PV": pv_cost,
            "Inverters": inv_cost,
            "LiFePO4 BESS": batt_cost,
            "Energy Routers": router_cost,
            "DC Ring Cable": cable_cost,
        },
        "payback_yr": payback_yr if payback_yr else 15.0,
        "irr_pct": round(irr_pct, 1),
        "cashflows_m_kes": [c / 1e6 for c in cashflows],
        "hours": hours,
        "soc_hist": soc_hist,
        "v_bus_hist": v_bus_hist,
        "p_share_hist": p_share_hist,
    }


@st.cache_data
def run_battery_sweep(
    geojson_path,
    estate_name,
    pv_kwp,
    dc_bus_v,
    cable_mm2,
    kplc_tariff_kes,
    retail_discount_pct,
    fixed_cap_kes_mo,
    anchor_kwh_day,
    lease_years,
    pv_usd_kwp,
    inv_usd,
    batt_usd_kwh,
    router_usd_hh,
    cable_usd_m,
    maint_pct,
    insur_pct,
    scada_kes_hh_mo,
    repl_yr,
    repl_pct,
) -> pd.DataFrame:
    """Sweeps battery size per house from 5.0 to 15.0 kWh to evaluate EIR vs. IRR trade-offs."""
    sweep_sizes = [5.0, 6.0, 7.0, 7.5, 8.0, 9.0, 10.0, 11.0, 12.0, 13.5, 15.0]
    rows = []
    for b_kwh in sweep_sizes:
        sim = run_estate_simulation(
            geojson_path, estate_name, pv_kwp, b_kwh, dc_bus_v, cable_mm2,
            kplc_tariff_kes, retail_discount_pct, fixed_cap_kes_mo, anchor_kwh_day, lease_years,
            pv_usd_kwp, inv_usd, batt_usd_kwh, router_usd_hh, cable_usd_m,
            maint_pct, insur_pct, scada_kes_hh_mo, repl_yr, repl_pct
        )
        rows.append({
            "Battery/Home (kWh)": b_kwh,
            "EIR (%)": sim["eir_pct"],
            "EENS (kWh/d)": sim["eens_kwh"],
            "SPV CapEx ($)": sim["capex_usd"],
            "CapEx/Home ($)": sim["capex_per_hh_usd"],
            "Payback (Yrs)": sim["payback_yr"],
            "15-Yr IRR (%)": sim["irr_pct"],
        })
    return pd.DataFrame(rows)


# ================= SIDEBAR CONTROLS =================
st.sidebar.header("1. Select or Upload Estate")
folder_estates = discover_local_estates(ESTATES_DIR)

if folder_estates:
    selected_label = st.sidebar.selectbox(
        f"Estates Folder ({len(folder_estates)} found)",
        list(folder_estates.keys()),
    )
else:
    selected_label = None
    st.sidebar.warning("No .geojson files found in estates/ folder.")

uploaded_file = st.sidebar.file_uploader("Or Upload New Estate (.geojson)", type=["geojson", "json"])

if uploaded_file is not None:
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".geojson")
    tmp.write(uploaded_file.getvalue())
    tmp.close()
    active_path = tmp.name
    active_name = uploaded_file.name.replace(".geojson", "").replace(".json", "").replace("_", " ").title()

    if st.sidebar.button("💾 Save to estates/ Folder"):
        save_dest = ESTATES_DIR / uploaded_file.name
        save_dest.write_bytes(uploaded_file.getvalue())
        st.sidebar.success(f"Saved {uploaded_file.name} to estates/!")
        st.rerun()
elif selected_label:
    active_path = folder_estates[selected_label]
    active_name = selected_label
else:
    st.error("Please add a .geojson file to the estates/ folder or upload one in the sidebar.")
    st.stop()

st.sidebar.header("2. Hardware & DC Mesh Sizing")
pv_kwp = st.sidebar.slider("PV per House (kWp)", 2.0, 6.0, 3.0, 0.5)
batt_kwh = st.sidebar.slider("Battery per House (kWh)", 5.0, 15.0, 10.0, 0.5)
dc_bus_v = st.sidebar.selectbox("Shared DC Bus Voltage (V)", [380.0, 48.0], index=0)
cable_mm2 = st.sidebar.selectbox("DC Ring Copper Size (mm²)", [2.5, 4.0, 6.0, 10.0, 50.0, 95.0], index=0)

st.sidebar.header("3. Lease-to-Own SPV Terms")
kplc_tariff = st.sidebar.slider("KPLC Tariff (KES/kWh)", 20.0, 40.0, 32.0, 1.0)
discount_pct = st.sidebar.slider("Resident Tariff Discount (%)", 5, 30, 15, 1)
fixed_fee = st.sidebar.number_input("Monthly Capacity Fee (KES)", 0, 5000, 2500, 250)
anchor_kwh = st.sidebar.slider("Shared Estate Borehole/Light Load (kWh/day)", 0, 80, 35, 5)
lease_yrs = st.sidebar.slider("Lease-to-Own Transfer Term (Years)", 6, 15, 10, 1)

st.sidebar.header("4. Unit CapEx ($ USD)")
pv_usd = st.sidebar.number_input("PV ($/kWp)", 100, 1200, 750, 25)
inv_usd = st.sidebar.number_input("Inverter ($/kWp)", 100, 500, 200, 10)
batt_usd = st.sidebar.number_input("LiFePO4 BESS ($/kWh)", 100, 800, 200, 10)
router_usd = st.sidebar.number_input("Energy Router ($/house)", 100, 900, 300, 25)

default_cable_prices = {2.5: 4.0, 4.0: 5.5, 6.0: 7.0, 10.0: 10.0, 50.0: 24.0, 95.0: 38.0}
cable_usd = st.sidebar.number_input(
    f"DC Cable Installed ({cable_mm2} mm², $/m)",
    min_value=1.0,
    max_value=100.0,
    value=default_cable_prices.get(cable_mm2, 10.0),
    step=0.5,
)

st.sidebar.header("5. OPEX")
maint_pct = st.sidebar.slider("Preventive Maint. & Tech (% CapEx/yr)", 0.25, 3.0, 1.0, 0.25)
insur_pct = st.sidebar.slider("Asset Insurance (% CapEx/yr)", 0.0, 2.0, 0.5, 0.1)
scada_kes_mo = st.sidebar.number_input("Cloud SCADA & M-Pesa Billing (KES/hh/mo)", 0, 2000, 350, 50)
repl_yr = st.sidebar.slider("BESS/Router Refurbishment Year", 5, 12, 8, 1)
repl_pct = st.sidebar.slider("BESS/Router Replacement Reserve (%)", 0, 80, 35, 5)

res = run_estate_simulation(
    active_path, active_name, pv_kwp, batt_kwh, dc_bus_v, cable_mm2,
    kplc_tariff, discount_pct, fixed_fee, anchor_kwh, lease_yrs,
    pv_usd, inv_usd, batt_usd, router_usd, cable_usd,
    maint_pct, insur_pct, scada_kes_mo, repl_yr, repl_pct
)

# ================= MAIN DASHBOARD =================
st.title(f"⚡ {res['estate_name']} — DC Meshgrid & Energy Router Planner")

c1, c2, c3, c4, c5, c6, c7 = st.columns(7)
c1.metric("Connected Homes", f"{res['n_houses']}")
c2.metric("Closed DC Ring", f"{res['ring_m']} m", f"{round(res['ring_m']/res['n_houses'], 1)} m/hh")
c3.metric("SPV Total CapEx", f"${res['capex_usd']:,}", f"${res['capex_per_hh_usd']:,}/hh")
c4.metric("Self-Sufficiency", f"{res['self_suff_pct']}%", f"{res['p2p_shared_kwh']} kWh/d P2P")
n1_label = f"N-1 PASS ({res['n1_worst_vdrop']}%)" if res["n1_all_pass"] else f"N-1 FAIL ({res['n1_worst_vdrop']}%)"
c5.metric(
    "Reliability (EIR)",
    f"{res['eir_pct']}%",
    n1_label,
    delta_color="normal" if res["n1_all_pass"] else "inverse",
)
c6.metric("SPV Payback", f"{res['payback_yr']} yrs")
c7.metric("SPV 15-Yr IRR", f"{res['irr_pct']}%")

tab1, tab2, tab3, tab4 = st.tabs([
    "🗺️ DC Ring Cabling Schematic",
    "🔋 24-Hr DC Droop & Reliability",
    "💰 SPV CapEx & Cash Flows",
    "🏢 Multi-Estate Portfolio Roll-Up",
])

with tab1:
    fig1, ax = plt.subplots(figsize=(10, 7.5))
    res["houses"].plot(ax=ax, facecolor="#e8eef5", edgecolor="#4a6fe3", linewidth=1.2)
    coords = res["coords_m"]
    for u, v, d in res["ring_graph"].edges(data=True):
        w = d["weight"]
        is_red = d.get("is_redundancy_tie", False)
        is_road = w > 18.0
        color, lw, ls = ("#7570b3", 2.5, "--") if is_red else (("#d95f02", 2.6, "-") if is_road else ("#1b9e77", 2.0, "-"))
        ax.plot([coords[u, 0], coords[v, 0]], [coords[u, 1], coords[v, 1]], color=color, lw=lw, ls=ls)
        ax.text(
            (coords[u, 0] + coords[v, 0]) / 2,
            (coords[u, 1] + coords[v, 1]) / 2,
            f"{w:.1f}m",
            fontsize=6.5,
            ha="center",
            bbox=dict(boxstyle="round,pad=0.12", facecolor="white", edgecolor=color, alpha=0.85),
        )
    ax.scatter(coords[:, 0], coords[:, 1], color="#d90429", s=45, zorder=5)
    for idx, row in res["houses"].iterrows():
        ax.annotate(
            row["house_id"],
            (coords[idx, 0], coords[idx, 1]),
            fontsize=7,
            fontweight="bold",
            xytext=(0, 6),
            textcoords="offset points",
            ha="center",
        )

    legend_handles = [
        mlines.Line2D([], [], color="#1b9e77", lw=2.0, ls="-", label="Primary DC Branch (≤ 18m)"),
        mlines.Line2D([], [], color="#d95f02", lw=2.6, ls="-", label="Road / Trench Crossing (> 18m)"),
        mlines.Line2D([], [], color="#7570b3", lw=2.5, ls="--", label="N-1 Redundancy Ring Tie"),
        mlines.Line2D([], [], color="#d90429", marker="o", linestyle="None", markersize=6, label="Energy Router Node"),
    ]
    ax.legend(handles=legend_handles, loc="upper right", frameon=True, facecolor="white", framealpha=0.92, fontsize=8.5)

    ax.set_title(f"{res['estate_name']} — {int(dc_bus_v)}V DC Closed-Ring Topology ({res['ring_m']} m)")
    ax.set_aspect("equal")
    st.pyplot(fig1)
    plt.close(fig1)

with tab2:
    fig2, axes = plt.subplots(3, 1, figsize=(10, 8), sharex=True)
    hrs = res["hours"]
    for i in range(res["n_houses"]):
        axes[0].plot(hrs, res["soc_hist"][i] * 100, color="steelblue", alpha=0.2)
    axes[0].plot(hrs, res["soc_hist"][0] * 100, color="#d90429", lw=2, label="H01 (Low Start: 22%)")
    axes[0].plot(hrs, res["soc_hist"][-1] * 100, color="#2b9348", lw=2, label=f"H{res['n_houses']:02d} (High Start: 85%)")
    axes[0].set_ylabel("Battery SoC (%)")
    axes[0].legend(loc="lower right")
    axes[0].grid(True, alpha=0.3)

    axes[1].axhline(0, color="black", lw=0.8)
    axes[1].plot(hrs, res["p_share_hist"][-1], color="#2b9348", lw=1.8, label=f"H{res['n_houses']:02d} (+Export/-Import)")
    axes[1].plot(hrs, res["p_share_hist"][0], color="#d90429", lw=1.8, label="H01 (+Export/-Import)")
    axes[1].set_ylabel("DC Bus Power (kW)")
    axes[1].legend(loc="upper right")
    axes[1].grid(True, alpha=0.3)

    axes[2].axhline(dc_bus_v, color="black", ls="--", lw=1)
    axes[2].fill_between(hrs, res["v_bus_hist"].min(axis=0), res["v_bus_hist"].max(axis=0), color="purple", alpha=0.2, label="Bus Voltage Spread")
    axes[2].plot(hrs, res["v_bus_hist"].mean(axis=0), color="purple", lw=2, label="Mean DC Voltage")
    axes[2].set_ylabel("DC Bus (V)")
    axes[2].set_xlabel("Hour of Day")
    axes[2].legend(loc="upper right")
    axes[2].grid(True, alpha=0.3)
    st.pyplot(fig2)
    plt.close(fig2)

    st.divider()
    st.subheader("🛡️ Supply Adequacy & N-1 Contingency Analysis")

    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Energy Index of Reliability (EIR)", f"{res['eir_pct']}%", "Target ≥ 99.0%")
    r2.metric("Expected Energy Not Served (EENS)", f"{res['eens_kwh']} kWh/day", "Grid backup draw")
    r3.metric("Loss of Load Probability (LOLP)", f"{res['lolp_pct']}%", f"{res['outage_hrs']} hrs/day backup")
    r4.metric(
        "N-1 Contingency Status",
        "PASS" if res["n1_all_pass"] else "FAIL",
        f"{res['n1_pass_summary']} • Max V-Drop {res['n1_worst_vdrop']}%",
        delta_color="normal" if res["n1_all_pass"] else "inverse",
    )

    if not res["n1_all_pass"]:
        st.error(
            f"⚠️ Some N-1 line outages cause islanding or exceed the 5.0% DC bus voltage drop limit "
            f"(worst: {res['n1_worst_vdrop']}%). Try increasing **DC Ring Copper Size (mm²)** or switching to **380V DC Bus**."
        )
    else:
        st.success(
            f"✅ All {res['n1_pass_summary']} single-line cable outages remain 100% connected within the ±5.0% voltage window "
            f"(worst-case voltage drop: **{res['n1_worst_vdrop']}%**)."
        )

    st.dataframe(res["n1_df"], width="stretch", hide_index=True)

with tab3:
    col_a, col_b = st.columns(2)
    with col_a:
        fig3a, ax3a = plt.subplots(figsize=(6.5, 4.5))
        cb = res["cost_breakdown"]
        bars = ax3a.bar(list(cb.keys()), [v / 1e3 for v in cb.values()], color=["#2a9d8f", "#457b9d", "#e9c46a", "#e76f51", "#264653"])
        ax3a.set_ylabel("CapEx ($ Thousands USD)")
        ax3a.set_title("SPV Hardware & Cabling CapEx Breakdown")
        ax3a.tick_params(axis="x", labelsize=8)
        for b in bars:
            ax3a.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.8, f"${b.get_height():.1f}k", ha="center", fontsize=8, fontweight="bold")
        st.pyplot(fig3a)
        plt.close(fig3a)

    with col_b:
        fig3b, ax3b = plt.subplots(figsize=(6.5, 4.5))
        yrs = np.arange(16)
        cum = np.cumsum(res["cashflows_m_kes"])
        ax3b.axhline(0, color="black", ls="--", lw=1)
        ax3b.axvline(lease_yrs, color="orange", ls=":", label=f"Transfer Yr {lease_yrs}")
        ax3b.plot(yrs, cum, marker="o", color="#1d3557", lw=2)
        ax3b.fill_between(yrs, 0, cum, where=(cum >= 0), color="#2b9348", alpha=0.2)
        ax3b.set_xlabel("Project Year")
        ax3b.set_ylabel("Cumulative Cash Flow (M KES)")
        ax3b.set_title(f"15-Yr SPV Cash Trajectory (IRR = {res['irr_pct']}%)")
        ax3b.legend()
        st.pyplot(fig3b)
        plt.close(fig3b)

    st.divider()
    st.subheader("⚖️ Battery Sizing Optimization: Reliability (EIR) vs. 15-Yr IRR")

    df_sweep = run_battery_sweep(
        active_path, active_name, pv_kwp, dc_bus_v, cable_mm2,
        kplc_tariff, discount_pct, fixed_fee, anchor_kwh, lease_yrs,
        pv_usd, inv_usd, batt_usd, router_usd, cable_usd,
        maint_pct, insur_pct, scada_kes_mo, repl_yr, repl_pct
    )

    viable = df_sweep[df_sweep["EIR (%)"] >= 99.0]
    if not viable.empty:
        sweet_row = viable.loc[viable["15-Yr IRR (%)"].idxmax()]
    else:
        sweet_row = df_sweep.loc[df_sweep["EIR (%)"].idxmax()]

    st.info(
        f"🎯 **Optimal Sweet Spot:** **{sweet_row['Battery/Home (kWh)']} kWh/home** hits "
        f"**{sweet_row['EIR (%)']}% EIR** while maximizing SPV return at **{sweet_row['15-Yr IRR (%)']}% IRR** "
        f"(${int(sweet_row['CapEx/Home ($)'] ):,}/home CapEx)."
    )

    sweep_col1, sweep_col2 = st.columns([1.25, 1])
    with sweep_col1:
        fig_sw, ax_eir = plt.subplots(figsize=(7.2, 4.3))
        ax_irr = ax_eir.twinx()

        x_b = df_sweep["Battery/Home (kWh)"]
        l1 = ax_eir.plot(x_b, df_sweep["EIR (%)"], marker="o", color="#0284c7", lw=2.3, label="Reliability — EIR (%)")
        l2 = ax_irr.plot(x_b, df_sweep["15-Yr IRR (%)"], marker="s", color="#ea580c", lw=2.3, linestyle="--", label="15-Yr SPV IRR (%)")

        ax_eir.axhline(99.0, color="#16a34a", linestyle=":", lw=1.2, label="99.0% EIR Target")
        ax_eir.axvline(batt_kwh, color="#64748b", linestyle="-.", lw=1.2, label=f"Selected ({batt_kwh} kWh)")
        ax_eir.scatter(
            [sweet_row["Battery/Home (kWh)"]],
            [sweet_row["EIR (%)"]],
            s=130,
            facecolor="#facc15",
            edgecolor="#0f172a",
            linewidth=1.5,
            zorder=6,
            label=f"Sweet Spot ({sweet_row['Battery/Home (kWh)']} kWh)",
        )

        ax_eir.set_xlabel("Battery Capacity per Home (kWh)")
        ax_eir.set_ylabel("Energy Index of Reliability — EIR (%)", color="#0284c7", fontweight="bold")
        ax_irr.set_ylabel("15-Yr Unlevered IRR (%)", color="#ea580c", fontweight="bold")
        ax_eir.set_title("Battery Sizing Trade-Off Curve (5–15 kWh/home)")
        ax_eir.grid(True, alpha=0.25)

        handles1, labels1 = ax_eir.get_legend_handles_labels()
        handles2, labels2 = ax_irr.get_legend_handles_labels()
        ax_eir.legend(handles1 + handles2, labels1 + labels2, loc="center right", fontsize=7.5, framealpha=0.92)

        st.pyplot(fig_sw)
        plt.close(fig_sw)

    with sweep_col2:
        st.dataframe(df_sweep, width="stretch", hide_index=True, height=340)

    st.divider()
    st.subheader("🏠 Homeowner Economics & Monthly Savings vs. KPLC")

    h1, h2, h3, h4 = st.columns(4)
    h1.metric(
        "KPLC Baseline Bill (Yr 1)",
        f"KES {res['hh_kplc_mo_kes']:,}/mo",
        f"{res['hh_monthly_kwh']} kWh/mo displaced",
    )
    h2.metric(
        f"SPV Lease Bill (Yrs 1–{lease_yrs})",
        f"KES {res['hh_spv_lease_mo_kes']:,}/mo",
        f"{res['hh_net_savings_mo_kes']:+,} KES/mo ({res['hh_net_savings_pct']:+.1f}%)",
    )
    h3.metric(
        f"Post-Transfer Bill (Yr {lease_yrs + 1}+)",
        f"KES {res['hh_post_transfer_mo_kes']:,}/mo",
        f"Save KES {res['hh_kplc_mo_kes'] - res['hh_post_transfer_mo_kes']:,}/mo (Yr-1 base)",
    )
    h4.metric(
        "15-Yr Household Net Savings",
        f"KES {res['hh_15yr_savings_kes']:,}",
        f"~${round(res['hh_15yr_savings_kes'] / 129.0):,} USD / home",
    )

    if res["hh_net_savings_mo_kes"] < 0:
        st.warning(
            f"⚠️ During Years 1–{lease_yrs}, the KES {fixed_fee:,}/mo flat fee exceeds the {discount_pct}% tariff discount "
            f"by **KES {abs(res['hh_net_savings_mo_kes']):,}/mo**. Increase the **Resident Tariff Discount (%)** or lower the "
            f"**Monthly Capacity Fee (KES)** in Section 3 to make homeowners cash-flow positive from Day 1."
        )
    else:
        st.success(
            f"✅ Homeowners save **KES {res['hh_net_savings_mo_kes']:,}/mo ({res['hh_net_savings_pct']}%)** from Day 1 during the lease, "
            f"and save **KES {res['hh_15yr_savings_kes']:,}** per household over 15 years."
        )

    st.divider()
    st.subheader("📄 Bill of Materials, OPEX & SPV Financial Summary")

    opex_bd = res["opex_breakdown_usd"]
    bom_rows = [
        {
            "Category": "CapEx (BoM)",
            "Item / Metric": f"Rooftop Solar PV Modules ({pv_kwp} kWp/hh)",
            "Quantity": f"{round(pv_kwp * res['n_houses'], 1)} kWp",
            "Unit Cost": f"${pv_usd:,.2f} / kWp",
            "Total (USD)": f"${res['cost_breakdown']['Solar PV']:,.2f}",
            "Total (KES)": f"KES {res['cost_breakdown']['Solar PV'] * 129.0:,.0f}",
        },
        {
            "Category": "CapEx (BoM)",
            "Item / Metric": f"Hybrid Solar Inverters ({pv_kwp} kWp/hh)",
            "Quantity": f"{round(pv_kwp * res['n_houses'], 1)} kWp",
            "Unit Cost": f"${inv_usd:,.2f} / kWp",
            "Total (USD)": f"${res['cost_breakdown']['Inverters']:,.2f}",
            "Total (KES)": f"KES {res['cost_breakdown']['Inverters'] * 129.0:,.0f}",
        },
        {
            "Category": "CapEx (BoM)",
            "Item / Metric": f"LiFePO4 Battery Storage ({batt_kwh} kWh/hh)",
            "Quantity": f"{round(batt_kwh * res['n_houses'], 1)} kWh",
            "Unit Cost": f"${batt_usd:,.2f} / kWh",
            "Total (USD)": f"${res['cost_breakdown']['LiFePO4 BESS']:,.2f}",
            "Total (KES)": f"KES {res['cost_breakdown']['LiFePO4 BESS'] * 129.0:,.0f}",
        },
        {
            "Category": "CapEx (BoM)",
            "Item / Metric": f"Bidirectional DC Energy Router ({int(dc_bus_v)}V Bus)",
            "Quantity": f"{res['n_houses']} units",
            "Unit Cost": f"${router_usd:,.2f} / unit",
            "Total (USD)": f"${res['cost_breakdown']['Energy Routers']:,.2f}",
            "Total (KES)": f"KES {res['cost_breakdown']['Energy Routers'] * 129.0:,.0f}",
        },
        {
            "Category": "CapEx (BoM)",
            "Item / Metric": f"Underground DC Ring Copper Cable ({cable_mm2} mm²)",
            "Quantity": f"{res['ring_m']} m",
            "Unit Cost": f"${cable_usd:,.2f} / m",
            "Total (USD)": f"${res['cost_breakdown']['DC Ring Cable']:,.2f}",
            "Total (KES)": f"KES {res['cost_breakdown']['DC Ring Cable'] * 129.0:,.0f}",
        },
        {
            "Category": "CapEx Total",
            "Item / Metric": "Total SPV CapEx",
            "Quantity": f"{res['n_houses']} Homes",
            "Unit Cost": f"${res['capex_per_hh_usd']:,.2f} / home",
            "Total (USD)": f"${res['capex_usd']:,.2f}",
            "Total (KES)": f"KES {res['capex_usd'] * 129.0:,.0f}",
        },
        {
            "Category": "OPEX (Annual Yr-1)",
            "Item / Metric": f"Preventive Maintenance & Field Tech ({maint_pct:.2f}% CapEx)",
            "Quantity": "Annual (4% esc.)",
            "Unit Cost": f"{maint_pct:.2f}% / yr",
            "Total (USD)": f"${opex_bd['Preventive Maint.']:,.2f} / yr",
            "Total (KES)": f"KES {opex_bd['Preventive Maint.'] * 129.0:,.0f} / yr",
        },
        {
            "Category": "OPEX (Annual Yr-1)",
            "Item / Metric": f"Asset Insurance ({insur_pct:.2f}% CapEx)",
            "Quantity": "Annual (4% esc.)",
            "Unit Cost": f"{insur_pct:.2f}% / yr",
            "Total (USD)": f"${opex_bd['Asset Insurance']:,.2f} / yr",
            "Total (KES)": f"KES {opex_bd['Asset Insurance'] * 129.0:,.0f} / yr",
        },
        {
            "Category": "OPEX (Annual Yr-1)",
            "Item / Metric": "Cloud SCADA, Telemetry & M-Pesa Billing",
            "Quantity": f"{res['n_houses']} homes",
            "Unit Cost": f"KES {scada_kes_mo:,} / hh / mo",
            "Total (USD)": f"${opex_bd['SCADA & Billing']:,.2f} / yr",
            "Total (KES)": f"KES {opex_bd['SCADA & Billing'] * 129.0:,.0f} / yr",
        },
        {
            "Category": "OPEX (One-Off Reserve)",
            "Item / Metric": f"Year-{repl_yr} BESS & Router Refurbishment ({repl_pct}%)",
            "Quantity": f"Year {repl_yr} (4% esc.)",
            "Unit Cost": f"{repl_pct}% BESS+Router",
            "Total (USD)": f"${opex_bd[f'Yr {repl_yr} Reserve']:,.2f} (base)",
            "Total (KES)": f"KES {opex_bd[f'Yr {repl_yr} Reserve'] * 129.0:,.0f} (base)",
        },
        {
            "Category": "Homeowner Economics",
            "Item / Metric": f"Yr-1 Monthly Bill vs. KPLC ({res['hh_monthly_kwh']} kWh/mo)",
            "Quantity": f"KES {res['hh_spv_lease_mo_kes']:,}/mo SPV",
            "Unit Cost": f"KES {res['hh_kplc_mo_kes']:,}/mo KPLC",
            "Total (USD)": f"${res['hh_net_savings_mo_kes'] / 129.0:,.2f} / mo saved",
            "Total (KES)": f"KES {res['hh_net_savings_mo_kes']:,} / mo saved ({res['hh_net_savings_pct']}%)",
        },
        {
            "Category": "Homeowner Economics",
            "Item / Metric": "15-Year Cumulative Homeowner Savings",
            "Quantity": f"Transfer Yr {lease_yrs}",
            "Unit Cost": f"KES {res['hh_post_transfer_mo_kes']:,}/mo post-transfer",
            "Total (USD)": f"${res['hh_15yr_savings_kes'] / 129.0:,.2f} / home",
            "Total (KES)": f"KES {res['hh_15yr_savings_kes']:,} / home",
        },
        {
            "Category": "Technical & Reliability",
            "Item / Metric": "Energy Index of Reliability (EIR) & N-1 Contingency",
            "Quantity": f"{res['eir_pct']}% EIR",
            "Unit Cost": f"{res['n1_pass_summary']} (Max V-Drop {res['n1_worst_vdrop']}%)",
            "Total (USD)": "-",
            "Total (KES)": f"EENS: {res['eens_kwh']} kWh/d • LOLP: {res['lolp_pct']}%",
        },
        {
            "Category": "Financial Summary",
            "Item / Metric": "SPV Payback Period & 15-Year Unlevered IRR",
            "Quantity": f"{res['payback_yr']} Years",
            "Unit Cost": f"{res['irr_pct']}% IRR",
            "Total (USD)": "-",
            "Total (KES)": f"KES {sum(res['cashflows_m_kes']):.2f}M Net 15-Yr CF",
        },
    ]

    df_export = pd.DataFrame(bom_rows)
    st.dataframe(df_export, width="stretch", hide_index=True)

    safe_filename = res["estate_name"].lower().replace(" ", "_").replace("'", "")
    st.download_button(
        label="⬇️ Download BoM & Financial Summary (CSV)",
        data=df_export.to_csv(index=False).encode("utf-8"),
        file_name=f"{safe_filename}_bom_financials.csv",
        mime="text/csv",
    )

with tab4:
    st.subheader(f"Combined SPV Portfolio Summary ({len(folder_estates)} Estates in Folder)")
    port_rows = []
    for name, path in folder_estates.items():
        if os.path.exists(path):
            r = run_estate_simulation(
                path, name, pv_kwp, batt_kwh, dc_bus_v, cable_mm2,
                kplc_tariff, discount_pct, fixed_fee, anchor_kwh, lease_yrs,
                pv_usd, inv_usd, batt_usd, router_usd, cable_usd,
                maint_pct, insur_pct, scada_kes_mo, repl_yr, repl_pct
            )
            port_rows.append({
                "Estate": r["estate_name"],
                "Homes": r["n_houses"],
                "DC Ring (m)": r["ring_m"],
                "SPV CapEx ($)": r["capex_usd"],
                "CapEx/Home ($)": r["capex_per_hh_usd"],
                "Yr-1 OPEX ($)": r["yr1_opex_usd"],
                "HH Savings (KES/mo)": r["hh_net_savings_mo_kes"],
                "EIR (%)": r["eir_pct"],
                "N-1 Status": "PASS" if r["n1_all_pass"] else "FAIL",
                "Payback (Yrs)": r["payback_yr"],
                "15-Yr IRR (%)": r["irr_pct"],
            })
    if port_rows:
        df_port = pd.DataFrame(port_rows)
        st.dataframe(df_port, width="stretch", hide_index=True)
        tot_homes = df_port["Homes"].sum()
        tot_capex = df_port["SPV CapEx ($)"].sum()
        avg_irr = round(df_port["15-Yr IRR (%)"].mean(), 1)
        st.success(f"**Combined Portfolio:** {tot_homes} Homes | Total SPV CapEx: **${tot_capex:,}** | Average Unlevered IRR: **{avg_irr}%**")