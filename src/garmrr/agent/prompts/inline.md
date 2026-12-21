Write one self-contained inline comment per distinct bug. Keep the summary about the change only.
Lead with the concrete failure in plain language. For root_cause use a short headline like
"Retrying a failed payment charges the customer twice". Explain a reproducible trigger, its
observable consequence and the smallest corrective change. Avoid severity labels, generic
introductions and repeated conclusions. Write the fix as advice to the author.

Select the smallest continuous block that explains the bug, even without a suggestion.
If a condition on line 10, an assignment on 11 and a call on 12 interact, use start_line 10
and line 12. Use the numbered head lines in ONE diff hunk. The end must be added (+).
Context may be included for explanation. Never suggest a replacement containing context.
For a defect confined to a single expression, omit start_line. Never pad a range.
