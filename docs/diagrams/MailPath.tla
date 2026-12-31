---------------------- MODULE MailPath ----------------------
VARIABLES stage, newMessage, checked
vars == <<stage, newMessage, checked>>
Init == /\ stage = "start" /\ newMessage \in BOOLEAN /\ checked = FALSE
Gate == /\ stage = "start"
        /\ stage' = IF newMessage THEN "yes" ELSE "no"
        /\ UNCHANGED <<newMessage, checked>>
Work == /\ stage = "yes" /\ stage' = "work"
        /\ UNCHANGED <<newMessage, checked>>
Check == /\ stage = "work" /\ stage' = "check"
         /\ checked' \in BOOLEAN /\ UNCHANGED newMessage
Finish == /\ stage = "check"
          /\ stage' = IF checked THEN "done" ELSE "failed"
          /\ UNCHANGED <<newMessage, checked>>
Stop == /\ stage \in {"done", "no", "failed"} /\ UNCHANGED vars
DecodeError == /\ stage = "work" /\ stage' = "no"
        /\ checked' = FALSE /\ UNCHANGED newMessage
Next == DecodeError \/ Gate \/ Work \/ Check \/ Finish \/ Stop
Prerequisite == stage \in {"yes", "work", "check", "done"} => newMessage
Completion == stage = "done" => (newMessage /\ checked)
NoFalseSuccess == stage = "failed" => ~checked
========================================================================
