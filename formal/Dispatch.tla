----------------------------- MODULE Dispatch -----------------------------
EXTENDS Naturals

\* One approved check offer. Claim and the final pre-send check are separate
\* transactions. A send counts a possible dispatch, not a worker execution.
\* One recoverable preflight failure. Only its retry is bounded here.
CONSTANT Fault
VARIABLES phase, retried, sends, current, reply, first, view
vars == <<phase, retried, sends, current, reply, first, view>>

Init ==
    /\ phase = "queued"
    /\ retried = FALSE
    /\ sends = 0
    /\ current = TRUE
    /\ reply = 0
    /\ first = 0
    /\ view = "none"

\* Competing callers serialize at _claim. A stored answer wins over a send.
Claim ==
    /\ phase = "queued" /\ current /\ reply = 0
    /\ phase' = "checking"
    /\ UNCHANGED <<retried, sends, current, reply, first, view>>

PreflightFailure ==
    /\ phase = "checking" /\ current /\ reply = 0 /\ ~retried
    /\ phase' = "queued"
    /\ retried' = TRUE
    /\ UNCHANGED <<sends, current, reply, first, view>>

Send ==
    /\ phase = "checking" /\ current /\ reply = 0
    /\ phase' = "sent"
    /\ sends' = sends + 1
    /\ UNCHANGED <<retried, current, reply, first, view>>

\* _process cannot tell whether the remote worker received the brief.
Timeout ==
    /\ phase = "sent" /\ current /\ reply = 0
    /\ phase' = IF Fault = "resend" THEN "queued" ELSE "uncertain"
    /\ UNCHANGED <<retried, sends, current, reply, first, view>>

\* exchange.reply may also arrive outside queue run, including before a
\* claim or after a timeout. Identical repeats and conflicts leave the
\* same stored answer. 'first' records the original answer for comparison.
Deliver(answer) ==
    /\ current
    /\ reply' = IF reply = 0 \/ Fault = "replace" THEN answer ELSE reply
    /\ first' = IF first = 0 THEN answer ELSE first
    /\ UNCHANGED <<phase, retried, sends, current, view>>

\* _refresh reconciles the row separately from the read-only receipt path.
Refresh ==
    /\ ~current \/ reply # 0
    /\ phase' = IF current THEN "answered" ELSE "stale"
    /\ UNCHANGED <<retried, sends, current, reply, first, view>>

\* Revocation or changed input/version closes this offer. The old queue
\* row can still say answered. A previous read is not a new publication.
Invalidate ==
    /\ current
    /\ current' = FALSE
    /\ view' = "none"
    /\ UNCHANGED <<phase, retried, sends, reply, first>>

\* _reply_in_snapshot revalidates the offer even before queue refresh.
\* Answer 1 matches the expected digest. Answer 2 requires manual review.
Read ==
    /\ view' = IF reply = 0 \/ (~current /\ Fault # "stale")
               THEN "none"
               ELSE IF reply = 1 THEN "checked" ELSE "review"
    /\ UNCHANGED <<phase, retried, sends, current, reply, first>>

Next ==
    \/ Claim \/ PreflightFailure \/ Send \/ Timeout
    \/ \E answer \in {1, 2} : Deliver(answer)
    \/ Refresh \/ Invalidate \/ Read

Spec == Init /\ [][Next]_vars

AtMostOneSend == sends <= 1
FirstAnswerKept == reply = first
CurrentReceiptOnly == view # "none" => current /\ reply # 0
CheckMatches == (view = "checked" => first = 1) /\ (view = "review" => first = 2)
=============================================================================
