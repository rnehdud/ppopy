"""Certify a question by replaying two substantive answers against the same scoped KB facts.

All hypothetical facts live only in this function. Only a supported, evidenced
change of consumer guidance counts; a different internal state or rule ID doesn't.
"""
from itertools import product
from .decision import CONFIG, observation


def certify(question, paths, limit):
    spent = 0
    field = question["id"].split("|", 1)[1]
    for judge, state, rule, completion in paths:
        choices = {q["field"]: q["choices"].keys() - CONFIG["nonanswers"].keys()
                   for q in judge.questions.values()}
        allowed = [sorted(set(v) & choices[k]) for k, v in completion.items()]
        alternatives = sorted(choices[field] - set(completion[field]))
        if not alternatives:
            continue
        for vals in product(*allowed):
            assumption = dict(zip(completion, vals))
            facts = {**state["facts"], **{k: observation(v, 0) for k,v in assumption.items()}}
            def outputs(f):
                return {d["text"]:d["id"] for d in judge.inspect({**state,"facts":f})["decisions"] if d["evidence"]}
            if spent >= limit:
                return None, spent, True
            yes = outputs(facts); spent += 1
            texts = [t for t, rid in yes.items() if rid == rule.split(":")[0]]
            if not texts:
                continue
            for alt in alternatives:
                if spent >= limit:
                    return None, spent, True
                other = outputs({**facts,field:observation(alt,0)}); spent += 1
                if any(t not in other for t in texts):
                    return {"card":judge.card, "scope":state["target"],
                            "if_also_confirmed":{k:v for k,v in assumption.items() if k!=field},
                            "answers":[assumption[field],alt],"actions":[list(yes.values()),list(other.values())]}, spent, False
    return None, spent, False
