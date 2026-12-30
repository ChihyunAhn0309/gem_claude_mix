"""Synthetic, offline checks for the standalone scorecard. No user data or files."""
from collections import Counter
from html.parser import HTMLParser
from itertools import combinations
import unittest

if __package__:
    from .quality_view import render
else:
    from quality_view import render


def fixtures():
    records, replays = [], []
    models = ["56", "55", "N", "C"]
    for model, name, count in zip(models, ["claude-opus-5-6", "claude-opus-5-5",
                                           "gemini-4-neon", "gemini-4-carbon"], [5,5,4,3]):
        steps = ["low", "medium", "high", "xhigh", "max"][:count]
        conditions = [("solve","main",steps[-1]), ("solve","holdout",steps[-1]),
                      ("review","system",steps[-1])] + [("effort","system",s) for s in steps]
        for stage, split, step in conditions:
            observed = name if model.isdigit() else name + "-" + step
            records.append(dict(model=model, stage=stage, effort=step, split=split, status="ok",
                                score=87.5 if stage == "review" else 75, observed=observed,
                                perfect=3, fields_correct=14, fields_total=19))
    for n in range(1,5):
        for group in combinations(models,n):
            for lead in group:
                replays.append(dict(members=list(reversed(group)), lead=lead, main=75, holdout=75,
                                    system=75, overall=75, perfect=12, unavailable=[]))
    return records, replays


class Scan(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.classes, self.sizes, self.leads = Counter(), Counter(), Counter()
        self.links, self.ids, self.stack = [], [], []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        row = dict(attrs)
        if tag not in {"meta","br","hr","input","link","img"}:
            self.stack.append(tag)
        classes = row.get("class", "").split()
        self.classes.update(classes)
        if "combo" in classes:
            self.sizes[row["data-size"]] += 1
            self.leads[row["data-lead"]] += 1
        self.links.extend(value for key,value in attrs if key in ("href","src","action"))
        if "id" in row:
            self.ids.append(row["id"])

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            raise AssertionError(f"Incorrect closing tag {tag}")


class QualityView(unittest.TestCase):
    def test_complete_matrix_all_teams_and_filters(self):
        records, votes = fixtures()
        page = render(records, votes)
        scan = Scan(page)
        self.assertFalse(scan.stack)
        self.assertEqual(scan.classes["trial"],17)
        self.assertEqual(scan.classes["na"],3)
        self.assertEqual(scan.classes["review-score"],4)
        self.assertEqual(scan.sizes,{"1":4,"2":12,"3":12,"4":4})
        self.assertEqual(scan.leads,{"56":8,"55":8,"C":8,"N":8})
        self.assertEqual(page.count("+12.50점"),4)
        self.assertIn("<strong>29</strong> / 29",page)
        self.assertIn("종합 평가 가능 32 / 32개",page)
        self.assertIn("2026-12-31",page)
        self.assertIn("GUIDE.html",scan.links)
        self.assertTrue(all(v == "GUIDE.html" or v.startswith("#") and v[1:] in scan.ids
                            for v in scan.links))
        self.assertEqual(len(scan.ids),len(set(scan.ids)))
        self.assertTrue({"leader","size","shown"}.issubset(scan.ids))
        self.assertNotIn("<sup",page)
        self.assertNotIn("https://",page)
        self.assertNotIn("fetch(",page)
        self.assertIn('name="viewport"',page)
        self.assertEqual(page,render(records[::-1],votes[::-1]))

    def test_solo_scores_come_from_replay(self):
        records,votes = fixtures()
        votes[0].update(overall=71.23456,perfect=8)
        first = render(records,votes).split('<section id="effort">')[0]
        self.assertIn("71.23",first)
        self.assertIn("완전 정답 8/16",first)
        self.assertEqual(first.count("완전 정답 12/16"),3)

    def test_missing_zero_unknown_and_failure_are_distinct(self):
        records,votes = fixtures()
        records[0].update(score=0,observed=None)
        records[1].update(score=None,status="error")
        votes[0].update(unavailable=["main"], main=None, overall=None, perfect=None)
        page = render(records,votes)
        self.assertIn("<b>0.00</b><sup",page)
        self.assertIn("<strong>28</strong> / 29",page)
        self.assertIn("종합 평가 가능 31 / 32개",page)
        self.assertIn("미채점",page)
        empty = render([],[])
        self.assertIn("기록 없음",empty)
        self.assertIn("종합 평가 가능 0 / 32개",empty)
        self.assertEqual(Scan(empty).classes["combo"],32)
        self.assertNotIn("<b>0.00</b>",empty)

    def test_no_free_text_and_no_invalid_numbers(self):
        records,votes = fixtures()
        unsafe = 'private-account@example.org<script>alert(7)</script>'
        records[0].update(observed=unsafe, account=unsafe, answers=unsafe, score=86.543)
        records[1].update(status=unsafe,score=85.43)
        records[2].update(score=float("nan"))
        records[3].update(score=True)
        records[4].update(score=10**500)
        records.append({"model":unsafe,"score":99})
        votes[1].update(lead=unsafe)
        votes[2].update(system=unsafe,overall=float("inf"))
        page = render(records,votes)
        self.assertNotIn("private-account",page)
        self.assertNotIn("alert(7)",page)
        self.assertNotIn("85.43",page)
        self.assertIn("86.54",page)
        self.assertIn("<strong>25</strong> / 29",page)
        self.assertEqual(page.count("<script>"),1)
        self.assertFalse(Scan(page).stack)


if __name__ == "__main__":
    unittest.main()
