# Person-guided pipe assembly

Use only when the person directs individual pipe-assembly steps. Work one requested step at a time; do not advance to later decisions.

1. Reuse saved raw detections unless new detection is requested or the source evidence is inadequate. Record actual new model usage and cost; do not invent a cost.
2. For un-patching, transform tile coordinates to the verified crop, deduplicate overlap records, assemble source-backed polylines, and render a full-crop overlay. Remove instrument impulse links from pipe candidates before pairing junctions.
3. Save each step's inputs, parameters, decisions, counts, overlay and check under `audit/step-N/`. Record the person's guidance verbatim in `guided-step.md`.
4. Keep the active `deliver/` untouched until the guided merge is agreed. Preserve superseded work under `audit/superseded/`.
5. Apply only the decisions authorized for the current step. Do not infer line identity, device continuity, branches, flow or size before the relevant step.
6. Save new drawing-specific instructions as versioned run inputs. Do not modify the skill or shared rules to encode one sheet's geometry or conclusions.
7. Preserve immutable pipe sections and their source polylines. Review physical joins before assigning line identity. Log each accepted join with rule and source evidence; keep rejected candidates. Each section must belong to one final line or be explicitly orphan/HOLD.
8. Assign exact printed line identity from visible label/leader evidence. Keep each section's size, class and insulation as a designation span; a core line number may span changes. Treat reducer connection callouts as connection sizes, not parent line sizes. Infer size only from demonstrated continuity; record `size_inferred`, `size_basis` and `HOLD`.
9. Assign flow direction per section from arrows first and supported engineering evidence second. Do not use inferred flow to prove a join. Give the final line one direction only if its sections agree; otherwise keep line-level flow HOLD and all section directions.
10. Keep connectivity, identity, flow and designation statuses separate. Every unresolved item needs a stable HOLD record with source coordinates, candidates, evidence and affected fields. Verify multi-section line connectivity from accepted joins and review the full-sheet overlay.
11. Reconcile counts and statuses across registers, graphs, overlays, HOLD list and reports before export. Do not claim engineering acceptance while review is pending.
