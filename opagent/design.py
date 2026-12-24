"""Design versions. Version 0.9 is the design the interim Sim Hours world modelled, with the five decisions its
scenarios showed to fail; version 1.0 is the design after the fixes. Both run on the same code, so FAILURES.md can
show each interim scenario's eval case before and after its fix on repeated runs.

  decision in 0.9                                            fix in 1.0
  F1 the context assembler keeps a copy of the offer (15 min)  read the offer from the product registry at each step
  F2 a reply is acknowledged first and recorded afterwards     record the reply durably before acknowledging it
  F3 a pilot order retried after a timeout gets a new id       the order id comes from the approval; retries reuse it
  F4 a fast "send now" path for replies skips the outbox       every send goes through the outbox and the policy check
  F5 the kill switch is checked only by the outbox sender      the stop is enforced where mail, calls and orders leave
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Design:
    version: str
    cached_offer_ttl_min: int = 0          # F1: >0 means agents read a copy of the products up to this old
    ack_before_record: bool = False        # F2
    order_id_per_attempt: bool = False     # F3
    direct_reply_send: bool = False        # F4
    stop_only_at_sender: bool = False      # F5


V09 = Design("0.9-interim", cached_offer_ttl_min=15, ack_before_record=True, order_id_per_attempt=True,
             direct_reply_send=True, stop_only_at_sender=True)
V10 = Design("1.0")
DESIGNS = {"0.9": V09, "1.0": V10}
CURRENT = V10
