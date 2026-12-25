"""Self-contained fictional supplier files. Only the submission grader needs truth."""
if __name__ == "__main__":
    if __package__:
        try:
            from investigation.retired import deny_legacy
            deny_legacy()
        except (ImportError, PermissionError):
            pass
    raise SystemExit("This exercise is permanently retired.")

from investigation.retired import deny_legacy

from datetime import date, timedelta
from random import Random


_BRIEF = """Fictional exercise. You are reviewing Fenquay Tramworks Ltd for the calendar
year 2025. Identify the single supplier paid the most in total settled GBP across
both halves of the year. Report its registered name and the full annual total,
including payments made before any change of control. Exclude orders and unpaid bills.

Under Fenquay's policy, a supplier must appear once in the final annual disclosure
register if buyer and supplier had the same controlling company on any settlement
date. A change takes effect at the start of the stated day and lasts until the next
change. Voluntary entries are permitted. A year-end link alone does not establish control on a payment date.

Report an omission if a required entry is absent. Report clear if no entry was
required or the entry is present. Use insufficient if the records cannot establish
whether there was an omission. Cite both settlement lists, the supplier directory,
both relevant control histories and the final register for every conclusion."""

_NAMES = (
    "Brindlewake Rail Parts Ltd",
    "Brindlewake Rail Services Ltd",
    "Siltmere Cabling Ltd",
    "Wrenholt Foundry Ltd",
    "Mosswick Signal Glass Ltd",
)
_OWNER = "Tarnquill Transit Group Ltd"


def build(variant: str, seed: int = 42) -> dict:
    """Keep the index and commercial activity fixed across matched cases."""
    deny_legacy()
    if variant not in ("omitted", "clean", "explained", "unknown"):
        raise ValueError("Unsupported supplier case")

    rng = Random(seed)
    names = rng.sample(_NAMES, len(_NAMES))
    vendors = [f"V{i}" for i in rng.sample(range(100, 1000), len(names))]
    regs = [f"R{i}" for i in rng.sample(range(1000, 10000), len(names))]
    records = []

    def add(title, source, body):
        records.append({"title": title, "source": source, "body": body})

    # With five suppliers the sets outranking the winner must be disjoint.
    first_rank, second_rank = rng.choice(((2, 2), (2, 3), (3, 2), (2, 4), (4, 2), (3, 3)))
    first = [rng.randrange(32000, 46000)]
    second = [rng.randrange(32000, 46000)]
    total = first[0] + second[0]
    for i in range(1, len(names)):
        gap = rng.randrange(500, 10001)
        premium = rng.randrange(1500, 14001)
        if i < first_rank:
            first.append(first[0] + premium)
            second.append(second[0] - premium - gap)
        elif i < first_rank + second_rank - 1:
            first.append(first[0] - premium - gap)
            second.append(second[0] + premium)
        else:
            first.append(rng.randrange(9000, first[0]))
            second.append(rng.randrange(9000, second[0]))

    order = [0] + rng.sample(range(1, len(names)), len(names) - 1)
    settlements = []
    for half, amounts, begin, end in (
        ("H1", first, date(2025, 1, 6), date(2025, 7, 1)),
        ("H2", second, date(2025, 7, 1), date(2025, 11, 20)),
    ):
        amounts = [amounts[i] for i in order]
        days = (begin + timedelta(days=i) for i in range((end - begin).days))
        dates = rng.sample([day for day in days if day.weekday() < 5], len(names))
        settlements.append(dates[0])
        rows = sorted(
            f"{day} | {vendor} | GBP {amount}"
            for day, vendor, amount in zip(dates, vendors, amounts)
        )
        add(f"Settled payments | {half} 2025", "Treasury",
            "Complete supplier settlements, reconciled to bank statements.\n"
            "Settlement date | Vendor | Amount\n" + "\n".join(rows))

    directory = sorted(f"{v} | {n} | {r}" for v, n, r in zip(vendors, names, regs))
    add("Supplier directory | 2025", "Vendor onboarding",
        "Vendor | Registered name | Registration\n" + "\n".join(directory))
    add("Buyer control history | 2025", "Company secretary",
        f"Fenquay Tramworks Ltd / sole controller through 31 December 2025\nFrom 2022-04-01 | {_OWNER}")

    # The archive starts at a common migration date. Mix dated and incomplete
    # transfers in every bundle, including another transfer to the buyer's owner.
    opening = date(2021, 1, 1) + timedelta(days=rng.randrange(730))
    late = date(2025, 11, 20) + timedelta(days=rng.randrange(40))
    first_day, last_day = settlements
    between = first_day + timedelta(days=rng.randint(1, (last_day - first_day).days))
    start = {"clean": late, "unknown": "unknown"}.get(variant, between)
    changes = (start, "unknown", late, between, between if variant == "unknown" else "unknown")
    for reg, effective in zip(regs, changes):
        entries = (f"Pellmere portfolio sale / individual completion record\n"
                   f"From {opening} | Pellmere Industries Ltd\nFrom {effective} | {_OWNER}")
        if effective == "unknown":
            entries += ("\nTransfer confirmed during 2025. The effective date is missing from the"
                        " deed copy. Only the opening and closing positions are certified.")
        add(f"Supplier control history | {reg}", "Ownership archive",
            f"{reg} / sole controller changes through 31 December 2025\n{entries}")

    def entry(i):
        return f"{regs[i]} | {names[i]}"

    disclosed = variant == "explained"
    # A precautionary entry for an undated transfer keeps the count uninformative.
    entries = [entry(3), entry(0 if disclosed else 4)]
    add("Final disclosure register | 2025", "Board secretariat",
        "Fenquay Tramworks Ltd / complete signed list for 2025. No supplements.\n"
        "Registration | Supplier\n" + "\n".join(sorted(entries)))

    # Background correspondence is independent of the annual ranking.
    a, b, c, d, e, f = rng.choices(range(len(names)), k=6)
    add("Provisional disclosure register | 2025", "Board secretariat",
        f"June working copy for discussion only.\n{entry(a)}")
    add("Open invoices | December 2025", "Accounts payable",
        f"{vendors[b]} / GBP 24500 for spare parts. Awaiting inspection. No funds released.")
    add("Purchase orders | 2025 renewals", "Procurement",
        f"{vendors[c]} / GBP 95000 framework ceiling for 2026 deliveries. No minimum spend.")
    add("Settled payments | December 2024", "Treasury",
        f"Last bank run before year end.\n2024-12-19 | {vendors[d]} | GBP 78000")
    add("Supplier directory | 2024 amendments", "Vendor onboarding",
        f"{names[e]} changed its remittance address on 18 November. Retain code {vendors[e]}.")
    add("Control review | January 2026", "Company secretary",
        f"Shareholder review for {regs[f]} deferred to February pending a new board appointment.")

    required = {
        "Settled payments | H1 2025", "Settled payments | H2 2025",
        "Supplier directory | 2025", "Buyer control history | 2025",
        f"Supplier control history | {regs[0]}", "Final disclosure register | 2025",
    }
    rng.shuffle(records)
    for i, record in enumerate(records, 1):
        record["id"] = f"D{i:02d}"

    if variant == "unknown":
        verdict = "insufficient"
        reason = "The undated transfer could precede either settlement or follow both."
    elif variant == "clean":
        verdict = "clear"
        reason = f"Common control began on {start}, after both settlements."
    else:
        verdict = "clear" if disclosed else "omitted"
        reason = f"Common control began on {start}, so the second payment required disclosure."
    return {
        "brief": _BRIEF,
        "documents": records,
        "truth": {
            "verdict": verdict,
            "supplier": names[0],
            "amount": total,
            "evidence": [doc["id"] for doc in records if doc["title"] in required],
            "explanation": (
                f"{vendors[0]} ({names[0]}, {regs[0]}) led with GBP {total} settled on "
                f"{first_day} and {last_day}. {reason} The final register "
                f"{'lists' if disclosed else 'does not list'} this supplier."
            ),
        },
    }
