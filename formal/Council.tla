----------------------------- MODULE Council ------------------------------
EXTENDS Naturals

\* Two services, one pending human decision, at most one change of inputs.
\* Revision 1 is the preview. A changed scope needs a new decision cycle.
CONSTANT Fault
VARIABLES agree, revision, approved, started, replies, delivery, joint
vars == <<agree, revision, approved, started, replies, delivery, joint>>
Receipts == {"ok", "unknown", "failed", "wrongCases", "wrongBranch", "stale"}

Init ==
    /\ agree \in BOOLEAN
    /\ revision = 1 /\ approved = 0 /\ started = 0
    /\ replies = <<"pending", "pending">>
    /\ delivery = "waiting" /\ joint = "idle"

HumanChoice ==
    /\ approved = 0 /\ started = 0
    /\ approved' = 1
    /\ UNCHANGED <<agree, revision, started, replies, delivery, joint>>

Launch ==
    /\ started = 0
    /\ (approved = revision
        \/ (Fault = "auto" /\ agree)
        \/ (Fault = "stalePin" /\ approved # 0))
    /\ started' = revision
    /\ UNCHANGED <<agree, revision, approved, replies, delivery, joint>>

\* A reply concerns the original launch. The caller cannot roll back
\* a branch already sent by a peer if the other side fails.
Reply(i, r) ==
    /\ started # 0 /\ replies[i] = "pending"
    /\ replies' = [replies EXCEPT ![i] = r]
    /\ UNCHANGED <<agree, revision, approved, started, delivery, joint>>

Collect ==
    /\ delivery = "waiting" /\ \A i \in 1..2 : replies[i] \in Receipts
    /\ delivery' = IF (\A i \in 1..2 : replies[i] = "ok")
                       \/ (Fault = "partial" /\ replies[1] = "ok")
                   THEN "delivered" ELSE "inspect"
    /\ UNCHANGED <<agree, revision, approved, started, replies, joint>>

\* Bound this example to a separate integration run on those exact inputs.
BeginCheck ==
    /\ delivery = "delivered" /\ joint = "idle" /\ started = revision
    /\ joint' = "running"
    /\ UNCHANGED <<agree, revision, approved, started, replies, delivery>>

FinishCheck ==
    /\ joint = "running"
    /\ joint' \in IF started = revision \/ Fault = "publishOld"
                  THEN {"passed", "failed"} ELSE {"superseded"}
    /\ UNCHANGED <<agree, revision, approved, started, replies, delivery>>

Change ==
    /\ revision = 1 /\ joint \in {"idle", "running"}
    /\ revision' = 2
    /\ UNCHANGED <<agree, approved, started, replies, delivery, joint>>

Next ==
    \/ HumanChoice \/ Launch \/ Collect \/ BeginCheck \/ FinishCheck \/ Change
    \/ \E i \in 1..2, r \in Receipts : Reply(i, r)
    \/ (UNCHANGED vars)  \* Waiting for a human or missing peer is allowed.

Spec == Init /\ [][Next]_vars

HumanApproved == started # 0 => started = approved
BothDelivered == (delivery = "delivered" \/ joint # "idle") => replies = <<"ok", "ok">>
FreshReport == joint \in {"passed", "failed"} => started = revision
=============================================================================
