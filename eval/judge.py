"""LLM-as-judge (different model family from the generators). Used for groundedness / citation accuracy / simulated reviewer.
Reported numbers from this judge are 'judge-audited'. Human audit sheet: eval/audit_sheet.csv (see judge_calibration.py)."""
import json, os, re, time
from openai import OpenAI
from src.config import load_yaml
from src.grounding import split_sentences, CITE_RE


class Judge:
    def __init__(self):
        cfg = load_yaml("models.yaml")
        self.m = cfg["judge"]; self.gw = cfg["gateway"]
        self.client = OpenAI(base_url=self.gw["base_url"], api_key=os.environ[self.gw["api_key_env"]], max_retries=1)
        self.cost = 0.0

    def _call(self, system, user, max_tokens=900):
        for attempt in range(2):
            try:
                r = self.client.chat.completions.create(model=self.m["id"], temperature=0, max_tokens=max_tokens, timeout=40,
                                                        extra_body={"reasoning": self.m.get("reasoning")} if self.m.get("reasoning") else None,
                                                        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
                self.cost += r.usage.prompt_tokens * self.m["price_in"] + r.usage.completion_tokens * self.m["price_out"]
                txt = r.choices[0].message.content or ""
                m = re.search(r"\{.*\}", txt, re.S)
                return json.loads(m.group(0))
            except Exception:
                time.sleep(1)
        return None

    def audit_draft(self, draft: str, sources: list):
        """Per-sentence verdicts for a draft against the sources it was given."""
        sents = split_sentences(draft)
        if not sents:
            return []
        src = "\n".join(f"[{s['id']}] {s['excerpt']}" for s in sources)
        lst = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(sents))
        sys_p = ("You are a strict fact-checking auditor for a support-desk assistant. For each numbered sentence decide: "
                 "factual (is it a factual claim about the product, a procedure step or an instruction? NOT factual: questions, requests to confirm something with the customer, agent notes that merely describe the ticket or which source/version a step came from, and offers to escalate); "
                 "supported (is every fact in it fully supported by ANY of the sources?); "
                 "cited_ok (is it supported by the specific source id(s) cited in square brackets? null if it has no citation). "
                 'Return ONLY JSON: {"sentences":[{"n":1,"factual":true,"supported":true,"cited_ok":true}]}')
        j = self._call(sys_p, f"SOURCES:\n{src}\n\nSENTENCES:\n{lst}")
        out = []
        for i, s in enumerate(sents):
            v = next((x for x in (j or {}).get("sentences", []) if x.get("n") == i + 1), None)
            out.append({"text": s, "cited": bool(CITE_RE.search(s)), "judged": v is not None, **(v or {})})
        return out

    def review(self, query, draft, item, sources=None):
        """Simulated agent reviewer. Decision in {approve, minor_edit, factual_edit, reject}. Sees the retrieved sources as ground truth."""
        facts = "; ".join(item["gold_phrases"] + item["required_keywords"]) or "n/a"
        src = "\n".join(f"[{s['id']}] {s['excerpt']}" for s in (sources or []))
        sys_p = ("You simulate a senior L2 support agent reviewing an AI-drafted reply before sending. The SOURCES are ground truth. "
                 "Extra correct detail taken from the sources is FINE. Choose: approve=send as is; minor_edit=wording/length only; "
                 "factual_edit=the draft contradicts the sources, states something not in them, omits the key reference facts, or gives unsafe advice; "
                 "reject=useless, or abstains although the sources contain the answer. "
                 'Return ONLY JSON {"decision":"approve|minor_edit|factual_edit|reject","reason":"<12 words"}.')
        j = self._call(sys_p, f"TICKET: {query}\nKEY REFERENCE FACTS THE REPLY MUST CONTAIN: {facts}\nSOURCES:\n{src}\nDRAFT:\n{draft}", 200)
        return j or {"decision": "unjudged", "reason": ""}
