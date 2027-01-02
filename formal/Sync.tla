------------------------------- MODULE Sync -------------------------------
EXTENDS Naturals, FiniteSets
CONSTANT Fault

\* One note and channel. Left edited twice offline (1 then 2), right once
\* (3). Common root omitted. Right is the only human resolution site.
\* 4 reviews {1,3}, 5 reviews {2,3}, 6 reviews {2,4} after a late edit.
Parents(r) == CASE r = 2 -> {1}
                [] r = 4 -> {1,3}
                [] r = 5 -> {1,2,3}
                [] r = 6 -> {1,2,3,4}
                [] OTHER -> {}
Heads(rs) == rs \ (UNION {Parents(r) : r \in rs})
Destination(r) == IF r <= 2 THEN 2 ELSE 1
Resolution(rs) == CASE rs = {1,3} -> 4
                    [] rs = {2,3} -> 5
                    [] rs = {2,4} -> 6
                    [] OTHER -> 0

VARIABLES tips, current, sent, copies, token
vars == <<tips, current, sent, copies, token>>
Init == /\ tips = <<{2}, {3}>>
        /\ current = <<2, 3>>
        /\ sent = {1,2,3}
        /\ copies = [r \in 1..6 |-> 0]
        /\ token = {}

\* Two deliveries per immutable packet, in arbitrary order. Keep the
\* local brief untouched while branches await manual review.
Deliver(r) ==
    LET i == Destination(r)
        live == Heads(tips[i] \cup {r})
        kept == IF Fault = "overwrite" /\ Cardinality(live) > 1
                THEN {r} ELSE live
    IN  /\ r \in sent /\ copies[r] < 2
        /\ copies' = [copies EXCEPT ![r] = @ + 1]
        /\ tips' = [tips EXCEPT ![i] = kept]
        /\ current' = [current EXCEPT ![i] =
               IF Cardinality(kept) = 1 THEN CHOOSE x \in kept : TRUE ELSE @]
        /\ UNCHANGED <<sent, token>>

\* The conflict token binds exactly the tips presented for review.
Preview == /\ Cardinality(tips[2]) > 1
           /\ token # tips[2]
           /\ token' = tips[2]
           /\ UNCHANGED <<tips, current, sent, copies>>

Resolve ==
    LET r == Resolution(token)
    IN  /\ r # 0
        /\ (token = tips[2] \/ Fault = "staleReview")
        /\ sent' = sent \cup {r}
        /\ tips' = [tips EXCEPT ![2] = {r}]
        /\ current' = [current EXCEPT ![2] = r]
        /\ token' = {}
        /\ UNCHANGED copies

\* Derive all observed packets from delivery counts, independently of
\* retained state. Every edit must survive or have a recorded descendant.
Known(i) == {r \in sent : Destination(r) # i \/ copies[r] > 0}
NoLostUpdate == \A i \in 1..2 : \A r \in Known(i) :
                    \E t \in tips[i] : t = r \/ r \in Parents(t)
CurrentIsFresh == \A i \in 1..2 :
    /\ current[i] \in tips[i]
    /\ tips[i] \subseteq Heads(Known(i))
    /\ Cardinality(tips[i]) > 1 =>
           current[i] = (IF i = 1 THEN 2 ELSE IF 4 \in sent THEN 4 ELSE 3)
CanResolve == Cardinality(tips[2]) > 1 => Resolution(tips[2]) # 0

Drained == \A r \in sent : copies[r] = 2
Agree == /\ current[1] = current[2]
         /\ current[1] \in {5,6}
         /\ tips[1] = {current[1]}
         /\ tips[2] = tips[1]

Next == \/ \E r \in 1..6 : Deliver(r)
        \/ Preview
        \/ Resolve
        \/ (Drained /\ Agree /\ UNCHANGED vars)

\* Finite deliveries and reviews. Progress assumes eventual delivery
\* and a human willing to confirm the latest conflict, even on re-review.
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)
Converges == <>(Drained /\ Agree)
=============================================================================
