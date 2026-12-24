"""Builds the links for the graph experiment from the latest report of each company. Costs about $0.30."""

import argparse

import budget
from answer_eval import key_for

from tenk.db import connect
from tenk.graph_links import build


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gemini-3.1-flash-lite")
    args = parser.parse_args()
    budget.check()
    with connect() as conn:
        count, usage = build(conn, args.model, key_for(args.model))
    budget.add(usage.cost(args.model))
    print(f"{count} links, {usage.calls} calls, ${usage.cost(args.model):.3f}")


if __name__ == "__main__":
    main()
