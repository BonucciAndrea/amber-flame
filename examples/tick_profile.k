/ examples/tick_profile.k  -  a realistic tick workload, for amber-flame.
/
/   amber-flame run examples/tick_profile.k --setup "gentq 2000000" -o tick --open
/
/ Every line is a statement, and every statement is a thing a tick analytics
/ session actually does: aggregate, join, bucket, window. Assignments are timed
/ whole (the profiler refuses to decompose them, because decomposing means
/ re-evaluating and re-evaluating an assignment changes the program).

/ ---- plain aggregation over one column ------------------------------------
sum trades`sz
avg trades`px
dev trades`px

/ ---- the same work through qSQL, so the two paths can be compared ----------
select vwap:wavg[sz;px], n:#px, shares:sum sz by sym from trades
select v:avg px by sym from trades where px>0

/ ---- the as-of join: the operation this engine exists for ------------------
aj[`sym`time; trades; quotes]

/ ---- one-minute bars: bucket, then group ----------------------------------
select open:first px, high:max px, low:min px, close:last px, vol:sum sz by sym,time:60000 xbar time from trades

/ ---- a window join: aggregate the book over an interval around each trade --
wj[(trades[`time]-120000; trades`time); `sym`time; trades; quotes; ((`maxAsk;max;`ask);(`minBid;min;`bid))]

/ ---- elementwise arithmetic over a whole column ---------------------------
avg (trades`px)*trades`sz
sum deltas trades`px
max deltas trades`px
