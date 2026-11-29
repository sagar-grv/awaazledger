"""Project a coordinating task from its own specialists' durable checkpoints."""

from app.sandbox.store import Task


def children_for(db, task: Task) -> list[Task]:
    ids = task.context.get("children", [])
    rows = db.query(Task).filter(Task.id.in_(ids), Task.owner == task.owner).all()
    children = {row.id: row for row in rows if row.context.get("master_id") == task.id}
    return [children[child_id] for child_id in ids if child_id in children]


def coordinated_state(children: list[Task]) -> tuple[str, str, int]:
    terminal = {"verified", "pending", "handoff", "failed", "cancelled"}
    completed = sum(child.state in terminal for child in children)
    states = {child.state for child in children}
    for state, message in (
        ("queued", "Specialists are working on this goal."),
        ("awaiting_approval", "A specialist is waiting for your approval."),
        ("needs_input", "A specialist needs more information."),
        ("blocked", "A specialist is blocked by sandbox policy."),
        ("paused", "A specialist task is paused."),
    ):
        if state in states:
            return state, message, completed
    if not states or "failed" in states:
        return "failed", "Review the individual specialist outcomes.", completed
    if states == {"cancelled"}:
        return "cancelled", "All specialist tasks were cancelled.", completed
    if states & {"pending", "handoff", "cancelled"}:
        return "pending", "Review specialist receipts and actions still pending.", completed
    return "verified", "All specialist results were verified.", completed
