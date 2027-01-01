"""Owner-private history of validated learned reports, not free-form SQL."""
from app.report_history import ReportHistory, history_store, learned_history_path
from app.learned_reports import Prepared, load_knowledge
from app.source_reports import SourcePreview, PreviewRequest
from app.data_sources import SourceConflict

RAW_FIELDS = (
    "metric_id", "label", "unit", "calculation", "metric_revision", "source_name",
    "table", "catalog_version", "group_label", "related_table", "related_pairs",
    "date_range", "time_group", "group_columns", "comparison_range", "executed_at",
    "local_tls_test", "rows",
)


class LearnedHistory(ReportHistory):
    snapshot_fields = (*RAW_FIELDS, "status", "title", "report_state")
    max_rows = 500
    max_snapshot_bytes = 4 * 1024 * 1024

    def __init__(self, path, owner_id):
        if not owner_id:
            raise ValueError("Learned history requires account ownership")
        super().__init__(path, owner_id)

    def save_run(self, plan, report):
        # No token, connection profile, model vocabulary, credentials or SQL.
        state = {
            "source_id": plan.knowledge.source_id,
            "snapshot_id": plan.knowledge.snapshot_id,
            "object_no": plan.candidate.object_no,
            "metric_id": plan.candidate.metric["id"],
            "spec": plan.spec.model_dump(mode="json"),
            "review": plan.review,
        }
        title = report["label"] + " | " + (
            "به تفکیک " + report["group_label"] if report["group_label"] else "جمع کل")
        snapshot = {k: report[k] for k in RAW_FIELDS}
        snapshot.update(status="ok", title=title, report_state=state)
        return self.save(plan.question, snapshot)


def learned_history(owner_id):
    # Separate physical DB, including when the administrator configures the
    # legacy path. No legacy NULL-owner access and no shared archive table.
    base = history_store().path
    return LearnedHistory(learned_history_path(base), owner_id)


def restore_plan(sources, entry, *, allow_untrusted=False):
    state = entry["report"].get("report_state")
    if not state:
        raise SourceConflict("برنامه ذخیره‌شده قابل اجرای مجدد نیست.")
    k = load_knowledge(sources, state["source_id"], allow_untrusted=allow_untrusted)
    if k.snapshot_id != state["snapshot_id"]:
        raise SourceConflict("نسخه کاتالوگ تغییر کرده است؛ سؤال را دوباره برنامه‌ریزی کنید.")
    c = next((c for c in k.candidates.values()
              if c.object_no == state["object_no"] and c.metric["id"] == state["metric_id"]), None)
    if c is None:
        raise SourceConflict("شاخص ذخیره‌شده دیگر در دانش تأییدشده قابل استفاده نیست.")
    spec = PreviewRequest.model_validate(state["spec"])
    # Recheck all metric, semantic, calendar and relation revisions before
    # issuing a fresh confirmation. The actual execution checks them again.
    SourcePreview(sources)._checked(k.source_id, k.snapshot_id, c.object_no, c.metric["id"], spec)
    review = dict(state["review"], planning_model="saved_plan", local_tls=k.local_tls)
    return Prepared(k, c, spec, review, entry["question"], entry["id"])
