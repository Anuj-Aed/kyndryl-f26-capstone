from portauth_chain.profiles import d1_claims
from simulation.buyer import procurement


def start(task):
    task.require_role("coordinator")
    procurement.map_message_to_product(task.proposal, task.policy)
    task.events.emit(task.id, "Caldwell / Coordinator", "HANDOFF", "Read supplier email; delegate procurement with a 5% increase limit")
    task.delegate("coordinator", "procurement", d1_claims)
