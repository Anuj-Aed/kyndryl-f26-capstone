from portauth_chain.profiles import d1_claims


def start(task):
    task.events.emit(task.id, "Caldwell / Coordinator", "HANDOFF", "Read supplier email; delegate procurement with a 5% increase limit")
    task.delegate("coordinator", "procurement", d1_claims)
