----------------------------- MODULE Business ------------------------------
EXTENDS Naturals, Sequences, PolicyData

\* Four independent tables: first advisor A and B, second advisor A and B.
\* PolicyData contains only bounded integer constants. Positions are one-based.
VARIABLES history, nodes
vars == <<history, nodes>>
Init == /\ history = <<>>
        /\ nodes = <<1, 1, 1, 1>>

Advance(e) ==
    /\ Len(history) < Depth
    /\ history' = Append(history, e)
    /\ nodes' = [i \in 1..4 |-> Edges[i][nodes[i]][e]]

Next == \/ \E e \in 1..Width : Advance(e)
        \/ (Len(history) = Depth /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars

\* No request is made on empty input. Compare observations, never local state IDs.
Value(i) == Labels[i][nodes[i]]
SameMeaning == history # <<>> => Value(1) = Value(3) /\ Value(2) = Value(4)
\* Only checked after SameMeaning holds over the entire bounded domain.
SameOptions == history # <<>> => Value(1) = Value(2)
=============================================================================
