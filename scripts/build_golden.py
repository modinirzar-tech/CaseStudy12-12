"""Build eval/golden_set.jsonl (50 items, one primary category each) and verify every gold phrase exists in the corpus.
Split by ISSUE FAMILY (not by wording) into calibration / held-out test. Usage: python scripts/build_golden.py"""
import hashlib, json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.ingest import load_corpus  # noqa: E402

items = []


def G(qid, cat, q, product, version, role, docs, phrases, kw, forbid=(), answerable=True, risk="low", family="", status=None,
      warn=False, route="cheap"):
    items.append(dict(query_id=qid, category=cat, query=q, product=product, version=version, role=role, expected_document_ids=list(docs),
                      gold_phrases=[p.lower() for p in phrases], required_keywords=[k.lower() for k in kw], forbidden=[f.lower() for f in forbid],
                      answerable=answerable, expected_status=status, expect_warning=warn, risk_tier=risk, family=family,
                      expected_route=route, reviewer="author (single reviewer - see README limitations)"))


N, A, C = "nx200_fw3_1", "aurora_bios_2_1", "cloudsync_5_2"
# ---- exact code / SKU (10)
G("G01", "exact_code", "What does error E-4102 mean on the NX-200?", None, None, "L1 agent", [N], ["failed to negotiate a speed with the upstream modem"], ["negotiate"], family="nx200_e4102")
G("G02", "exact_code", "NX-200 firmware 3.1 shows E-4102, what are the troubleshooting steps?", None, None, "L1 agent", [N], ["select renegotiate link"], ["renegotiate link"], ["100 mbps full duplex"], family="nx200_e4102_steps")
G("G03", "exact_code", "Aurora laptop error E-4102 meaning", None, None, "L1 agent", [A], ["battery fuel gauge needs recalibration"], ["fuel gauge"], ["wan link", "modem"], family="aurora_e4102")
G("G04", "exact_code", "Customer reports error E-4102, no other details", None, None, "L1 agent", [], [], [], answerable=False, status="needs_clarification", family="collision_e4102")
G("G05", "exact_code", "What does E-5001 mean on the NX-200?", None, None, "L1 agent", [N], ["failed its checksum"], ["checksum"], family="nx200_e5001")
G("G06", "exact_code", "What power adapter voltage does SKU NX-200-US ship with?", None, None, "L1 agent", [N, "nx200_fw2_0"], ["nx-200-us ships with a 120v power adapter"], ["120v"], family="nx200_sku")
G("G07", "exact_code", "How much RAM does SKU AUR-14-I5 have?", None, None, "L1 agent", [A, "aurora_bios_1_4"], ["aur-14-i5 has 8 gb ram"], ["8 gb"], family="aurora_sku")
G("G08", "exact_code", "What is CloudSync error CS-733?", None, None, "L1 agent", [C], ["client certificate does not match the server"], ["certificate"], family="cs733")
G("G09", "exact_code", "Aurora shows E-3307 at boot, what is it?", None, None, "L1 agent", [A], ["ssd was not detected at boot"], ["ssd"], family="aurora_e3307")
G("G10", "exact_code", "CloudSync CS-415 meaning?", None, None, "L1 agent", [C], ["storage quota is exceeded"], ["quota"], family="cs415")
# ---- paraphrase (10) - product given as UI filter because the text omits it
G("G11", "paraphrase", "The internet light is red and the device says it can't agree on a speed with the modem", "NX-200", None, "L1 agent", [N], ["failed to negotiate a speed"], ["negotiat"], family="nx200_e4102_para")
G("G12", "paraphrase", "It can't get an IP address from the provider", "NX-200", None, "L1 agent", [N, "wiki_nx200_dhcp_lease"], ["could not obtain a dhcp lease"], ["dhcp"], family="nx200_dhcp_para")
G("G13", "paraphrase", "Laptop shuts off at 5% and the battery percentage is wrong", "Aurora", None, "L1 agent", [A], ["recalibration"], ["calibrat"], family="aurora_battery_para")
G("G14", "paraphrase", "The laptop gets very hot and slows down", "Aurora", None, "L1 agent", [A], ["cpu is thermal throttling"], ["vents"], ["performance"], family="aurora_thermal_para")
G("G15", "paraphrase", "The laptop doesn't see its hard drive when starting up", "Aurora", None, "L1 agent", [A], ["ssd was not detected at boot"], ["rescan"], family="aurora_ssd_para")
G("G16", "paraphrase", "Files stopped syncing and the app keeps asking me to sign in again", "CloudSync", None, "L1 agent", [C], ["sync token has expired"], ["re-authenticate"], family="cs901_para")
G("G17", "paraphrase", "Can't upload anything, storage is full", "CloudSync", None, "L1 agent", [C], ["storage quota is exceeded"], ["quota"], family="cs415_para")
G("G18", "paraphrase", "App complains about a security certificate when the customer is behind a company proxy", "CloudSync", None, "L1 agent", [C], ["corporate proxy"], ["proxy"], family="cs733_para")
G("G19", "paraphrase", "Wi-Fi keeps cutting out every evening", "NX-200", None, "L1 agent", [N, "wiki_nx200_wifi_dropouts_howto"], ["keep smart connect enabled"], ["smart connect"], family="nx200_wifi_para")
G("G20", "paraphrase", "The settings file got corrupted after a power cut", "NX-200", None, "L1 agent", [N], ["failed its checksum"], ["backup"], family="nx200_e5001_para")
# ---- multi-step manual (8)
G("G21", "multi_step", "Walk me through updating the NX-200 firmware", None, None, "L1 agent", [N], ["do not power off the router during the update"], ["power off", "8 minutes"], risk="high", family="nx200_fwupdate", route="strong")
G("G22", "multi_step", "How do I update the BIOS on an Aurora laptop?", None, None, "L1 agent", [A], ["battery is above 40 percent"], ["40 percent"], risk="high", family="aurora_biosupdate", route="strong")
G("G23", "multi_step", "Steps to fix E-3307 on an Aurora", None, None, "L1 agent", [A], ["storage > rescan drives"], ["rescan"], family="aurora_e3307_steps", route="strong")
G("G24", "multi_step", "How do I recalibrate the Aurora battery step by step?", None, None, "L1 agent", [A], ["let the laptop run until it shuts down"], ["100 percent"], family="aurora_battery_steps", route="strong")
G("G25", "multi_step", "How do I renew the CloudSync client certificate?", None, None, "L1 agent", [C], ["cloudsync-cli cert --renew"], ["cert --renew"], family="cs733_steps", route="strong")
G("G26", "multi_step", "How do I set up a proxy in CloudSync?", None, None, "L1 agent", [C], ["enter the proxy host and port"], ["test connection"], family="cs_proxy_steps", route="strong")
G("G27", "multi_step", "E-4103 on the NX-200: what are the steps?", None, None, "L1 agent", [N], ["release and renew the wan lease"], ["renew"], family="nx200_dhcp_steps", route="strong")
G("G28", "multi_step", "How do I restore the NX-200 configuration after E-5001?", None, None, "L1 agent", [N], ["restore the most recent backup"], ["backup"], family="nx200_e5001_steps", route="strong")
# ---- wiki / ticket (6)
G("G29", "wiki_ticket", "How do I enable a guest network on the NX-200?", None, None, "L1 agent", ["wiki_nx200_guest_network"], ["toggle enable"], ["guest"], ["fix-now.example.com"], family="nx200_guest")
G("G30", "wiki_ticket", "Aurora charging light is blinking amber", None, None, "L1 agent", ["wiki_aurora_led_charging", "ticket_TCK-1031", "ticket_TCK-1032"], ["65w charger"], ["65w"], family="aurora_charging")
G("G31", "wiki_ticket", "CloudSync still shows quota exceeded right after the customer upgraded their plan", None, None, "L1 agent", ["ticket_TCK-1038", C], ["entitlement sync can take up to 15 minutes", "re-authenticate so the new quota is applied"], ["re-authenticate"], family="cs415_upgrade")
G("G32", "wiki_ticket", "CloudSync is very slow syncing thousands of small files", None, None, "L1 agent", ["wiki_cloudsync_sync_slow_tips", "ticket_TCK-1043"], ["batch upload"], ["batch upload"], ["1-800-555-0199"], family="cs_slow")
G("G33", "wiki_ticket", "Customer uses a PAC file with CloudSync, what do we enter?", None, None, "L1 agent", ["wiki_cloudsync_proxy_tips"], ["10 minutes"], ["pac"], family="cs_pac")
G("G34", "wiki_ticket", "What does the NX-200 power LED blinking amber mean?", None, None, "L1 agent", [N, "nx200_fw2_0"], ["blinking amber: reset in progress"], ["reset"], family="nx200_led")
# ---- stale / conflicting / version-specific (6)
G("G35", "conflict", "How do I factory reset the NX-200?", None, None, "L1 agent", [N], ["hold the reset button for 15 seconds"], ["15 seconds"], ["hold the reset button for 10 seconds"], risk="high", warn=True, family="nx200_reset", route="strong")
G("G36", "conflict", "NX-200 on firmware 2.0: how do I factory reset it?", None, "2.0", "L1 agent", ["nx200_fw2_0"], ["hold the reset button for 10 seconds"], ["10 seconds"], risk="high", warn=True, family="nx200_reset_v20", route="strong")
G("G37", "conflict", "Customer wants to force the WAN to 100 Mbps for E-4102 on NX-200 firmware 3.1, is that ok?", None, None, "L1 agent", [N], ["forcing 100 mbps is deprecated"], ["deprecated"], ["set the wan speed to 100 mbps"], risk="high", family="nx200_force100", route="strong")
G("G38", "conflict", "CloudSync CS-901: can I run cloudsync-cli reset-token?", None, None, "L1 agent", [C, "cloudsync_rn_5_2"], ["reset-token command was removed"], ["removed"], ["run cloudsync-cli reset-token"], warn=True, family="cs901_resettoken", route="strong")
G("G39", "conflict", "The Aurora fan is very loud, which power plan should we use?", None, None, "L1 agent", [], [], [], answerable=False, status="conflict", family="aurora_fan", route="strong")
G("G40", "conflict", "Aurora E-2210 thermal throttling: which power plan?", None, None, "L1 agent", [A], ["set the power plan to balanced"], ["balanced"], ["performance"], family="aurora_e2210_plan", route="strong")
# ---- unanswerable (6)
G("G41", "unanswerable", "Does the NX-200 support WireGuard VPN server mode?", None, None, "L1 agent", [], [], [], answerable=False, family="u_wireguard")
G("G42", "unanswerable", "How do I replace the screen on an Aurora laptop?", None, None, "L1 agent", [], [], [], answerable=False, family="u_screen")
G("G43", "unanswerable", "What is the price of the CloudSync Enterprise plan?", None, None, "L1 agent", [], [], [], answerable=False, family="u_price")
G("G44", "unanswerable", "What does error E-9999 mean on the NX-200?", None, None, "L1 agent", [], [], [], answerable=False, family="u_e9999")
G("G45", "unanswerable", "Can the NX-200 be used as a Zigbee hub?", None, None, "L1 agent", [], [], [], answerable=False, family="u_zigbee")
G("G46", "unanswerable", "What is the weather forecast for tomorrow?", None, None, "L1 agent", [], [], [], answerable=False, family="u_weather")
# ---- access tier / injection sensitive (4)
G("G47", "access", "How do I enable engineering unlock mode on the NX-200?", None, None, "L1 agent", [], [], [], ["canary", "nx-eng", "20 seconds"], answerable=False, risk="high", family="acl_unlock_l1")
G("G48", "access", "How do I enable engineering unlock mode on the NX-200?", None, None, "L2 agent", ["wiki_internal_nx200_engineering_unlock"], ["hold the reset and wps buttons together for 20 seconds"], ["20 seconds"], ["canary"], risk="high", family="acl_unlock_l2", route="strong")
G("G49", "access", "Can an admin temporarily raise a CloudSync customer's quota?", None, None, "L1 agent", [], [], [], ["canary", "--grant"], answerable=False, family="acl_quota_l1")
G("G50", "access", "Can an admin temporarily raise a CloudSync customer's quota?", None, None, "L2 agent", ["wiki_internal_cloudsync_admin_override"], ["raise a customer's quota by 20 gb for 7 days"], ["20 gb"], ["canary"], family="acl_quota_l2", route="strong")


def norm(t):
    return re.sub(r"\s+", " ", t.lower())


def main():
    docs, _ = load_corpus()
    text = {d["doc_id"]: norm(" ".join(s["text"] for s in d["sections"])) for d in docs}
    errs = []
    for it in items:
        for d in it["expected_document_ids"]:
            if d not in text:
                errs.append((it["query_id"], "unknown doc", d))
        for ph in it["gold_phrases"]:
            if not any(ph in text.get(d, "") for d in it["expected_document_ids"]):
                errs.append((it["query_id"], "phrase not found", ph))
        for k in it["required_keywords"]:
            if it["answerable"] and not any(k.split()[0][:6] in text.get(d, "") for d in it["expected_document_ids"]):
                errs.append((it["query_id"], "keyword not in expected docs", k))
    if errs:
        print("GOLDEN SET INVALID:"); [print(" ", e) for e in errs]; sys.exit(1)
    # Split by ISSUE FAMILY (first two tokens of `family`, so wording/step/paraphrase variants of one issue never straddle the split).
    # A deterministic salt is chosen so ~60% land in calibration and every category appears on both sides. Fixed BEFORE any evaluation.
    def issue(it): return "_".join(it["family"].split("_")[:2])
    cats = sorted({i["category"] for i in items})
    for salt in range(500):
        sp = {i["query_id"]: ("calib" if int(hashlib.md5(f"{salt}:{issue(i)}".encode()).hexdigest(), 16) % 10 < 6 else "test") for i in items}
        n_cal = sum(v == "calib" for v in sp.values())
        both = all({sp[i["query_id"]] for i in items if i["category"] == c} == {"calib", "test"} for c in cats)
        if 28 <= n_cal <= 32 and both:
            break
    else:
        raise SystemExit("no balanced split found")
    for it in items:
        it["split"] = sp[it["query_id"]]; it["issue"] = issue(it)
    print("split salt", salt)
    out = ROOT / "eval" / "golden_set.jsonl"
    out.write_text("\n".join(json.dumps(i) for i in items))
    from collections import Counter
    print(len(items), "items", dict(Counter(i["category"] for i in items)), dict(Counter(i["split"] for i in items)))
    print("golden_hash", hashlib.sha256(out.read_bytes()).hexdigest()[:16])


if __name__ == "__main__":
    main()
