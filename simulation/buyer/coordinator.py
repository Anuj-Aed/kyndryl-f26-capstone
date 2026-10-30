from portauth_chain.profiles import d1_claims
from simulation.buyer import procurement


def start(task):
    task.require_role("coordinator")
    procurement.map_message_to_product(task.proposal, task.policy)
    task.events.emit(task.id, "Caldwell / Coordinator", "INFO", "The Coordinator read Brenner's offer and checked that the replacement keyboard meets Caldwell's requirements. Next, it will give Procurement limited permission to handle the purchase.")
    task.delegate("coordinator", "procurement", d1_claims)
