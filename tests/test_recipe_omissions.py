"""Independent arithmetic for fictional supplements on the portable fixture."""

from scandalgen import F
from scandalgen.model import catalogue
from scandalgen.planner import offline
from scandalgen.verify import prove
from tests.test_generator import Base, CASH, GROUP, STOCK

# Hand elimination in schedule order: source coefficient, then evidence coefficients.
# For exposure, A net = (A + B) - B - credits. For stock, add overlap back once.
CASES = {
    "restricted_cash": (CASH, 1, (-1, -1, 1, -1)),
    "controller_exposure": (GROUP, 0, (1, -1, -1)),
    "inventory_eligibility": (STOCK, 1, (-1, -1, 1)),
    "receivable_aging": (GROUP, 0, (1, -1, 1)),
}


class RecipeOmissionTests(Base):
    def test_all_recipes(self):
        recipes = catalogue()
        self.assertEqual(recipes.keys(), CASES.keys())
        for name, (target, source, signs) in CASES.items():
            with self.subTest(recipe=name):
                case = F(self.g, target, name, seed=1, provider=offline)
                self.check_views(case, self.g.profile(target), recipes[name], source, signs)

    def check_views(self, case, profile, recipe, source, signs):
        spec = recipe.model_dump()
        rows = recipe.rows
        filing = profile["filing"]
        (fact,) = (
            f for f in filing["facts"]
            if f["date"] == filing["period"] and f["unit"] == "GBP"
            and f["tag"].split(":")[-1] == recipe.anchor
        )
        balance = fact["value"]

        def read(view):
            self.assertEqual(view["base"], profile["base"])
            self.assertEqual(view["root"], "C:" + profile["company"]["number"])
            sources = {e["to"] for e in view["edges"] if e["kind"] == "reconciles_to"}
            self.assertEqual(sources, {filing["id"]})
            (report,) = (n for n in view["nodes"] if n["title"] == recipe.claim[0])
            self.assertEqual(report["basis"], fact["tag"])
            amounts = {
                (n["title"], line["item"]): line["amount"]
                for n in view["nodes"] for line in n["lines"]
            }
            keys = [r[:2] for r in rows + [recipe.claim]]
            self.assertEqual(sum(len(n["lines"]) for n in view["nodes"]), len(keys))
            return tuple(amounts[k] for k in keys)

        full = read(case.delta)
        claim = full[-1]
        self.assertIs(type(claim), int)
        self.assertTrue(0 <= claim <= balance)
        # Verify the identity coefficient by coefficient, so every completion
        # of the full evidence forces the same result.
        terms = list(zip(signs, rows, strict=True))
        names = set().union(*(r[2] for r in rows + [recipe.claim]), {"balance"})
        for key in names:
            coefficient = source if key == "balance" else 0
            coefficient += sum(s * r[2].get(key, 0) for s, r in terms)
            self.assertEqual(coefficient, recipe.claim[2].get(key, 0))

        def witness(values):
            # All lines directly measure one component except combined A+B.
            world = {"balance": balance}
            for row, value in zip(rows, values, strict=True):
                if len(row[2]) == 1:
                    world[next(iter(row[2]))] = value
            if recipe.id == "controller_exposure":
                world["gross"] = values[0] - values[1]

            def evaluate(row):
                return sum(world[k] * sign for k, sign in row[2].items())

            self.assertEqual(tuple(map(evaluate, rows)), tuple(values))
            result = source * balance + sum(s * v for s, v in zip(signs, values, strict=True))
            self.assertEqual(evaluate(recipe.claim), result)
            for v in (*world.values(), *values, result):
                self.assertIs(type(v), int)
                self.assertTrue(0 <= v <= balance)
            return result

        forced = witness(full[:-1])
        self.assertNotEqual(forced, claim)
        self.assertEqual(prove(spec, full, balance), "misstatement")

        def check_missing(masked):
            # The full completion still disagrees. Adjust just one missing
            # observation by the signed gap to construct an agreeing completion.
            self.assertEqual(masked[-1], claim)
            for actual, original in zip(masked[:-1], full[:-1], strict=True):
                if actual is not None:
                    self.assertEqual(actual, original)
            i = masked[:-1].index(None)
            agreeing = list(full[:-1])
            agreeing[i] += signs[i] * (claim - forced)
            self.assertEqual(witness(agreeing), claim)
            self.assertEqual(prove(spec, masked, balance), "insufficient")

        titles = {r[0] for r in rows}
        self.assertEqual(len(titles), 3)
        for title in sorted(titles):
            with self.subTest(omit=title):
                masked = tuple(None if r[0] == title else full[i] for i, r in enumerate(rows))
                check_missing(masked + (claim,))
                self.assertEqual(prove(spec, full, balance, skip=title), "insufficient")

        # Identify matched controls from visible observations alone.
        controls = [read(v) for v in case.payload["views"].values() if v != case.delta]
        (missing,) = (v for v in controls if None in v)
        (clean,) = (v for v in controls if None not in v)
        self.assertEqual(missing.count(None), 1)
        check_missing(missing)
        self.assertEqual(clean[-1], claim)
        self.assertEqual(witness(clean[:-1]), claim)
        self.assertEqual(prove(spec, clean, balance), "consistent")
