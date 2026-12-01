"""Turn department results into the note Revenue Cycle reads."""

from __future__ import annotations

import re


def _figures(text: str) -> set[str]:
    return {match.group(0).replace(",", "") for match in re.finditer(r"\b\d[\d,]*\b", text)}


def find_conflicts(worker_outputs: list[dict[str, object]]) -> list[str]:
    populations: dict[str, list[str]] = {}
    for output in worker_outputs:
        department = str(output["department"])
        blob = " ".join(str(item) for item in output.get("key_aspects", []))
        for figure in _figures(blob):
            if len(figure) < 2:
                continue
            populations.setdefault(figure, []).append(department)
    # A conflict is two departments citing different headcounts, not the same number twice.
    cited: dict[str, str] = {}
    conflicts: list[str] = []
    for output in worker_outputs:
        department = str(output["department"])
        for aspect in output.get("key_aspects", []):
            if "covered population" not in str(aspect).lower():
                continue
            figures = _figures(str(aspect))
            for figure in figures:
                previous = cited.get("covered_population")
                if previous and previous != figure:
                    conflicts.append(
                        f"{department} states covered population {figure}, "
                        f"which does not match {previous}. Neither figure is chosen."
                    )
                elif not previous:
                    cited["covered_population"] = figure
    return conflicts


def synthesize(worker_outputs: list[dict[str, object]], unrecognized: list[str]) -> dict[str, object]:
    ordered = sorted(worker_outputs, key=lambda item: ("revenue", "clinical", "compliance").index(str(item["department_id"])))
    conflicts = find_conflicts(ordered)
    lines = ["Revenue Cycle can route this request without opening the PDF."]
    for output in ordered:
        lines.append(
            f"Ask {output['contact_name']} ({output['department']}), {output['contact_role']}."
        )
        for aspect in output["key_aspects"]:
            lines.append(f"- {aspect}")
        for question in output["open_questions"]:
            lines.append(f"- Open question: {question}")
    for name in unrecognized:
        lines.append(f"{name} is not a HealthCore proposal department, so no one is assigned.")
    for conflict in conflicts:
        lines.append(f"Conflict: {conflict}")
    return {"summary": "\n".join(lines), "conflicts": conflicts, "sections": ordered}
