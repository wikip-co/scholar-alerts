export const state = ({stage}) => ({
  "start": "Read",
  "no": "No new record",
  "yes": "Fetch new mail",
  "work": "Decode body",
  "check": "Commit message",
  "done": "Message stored",
  "failed": "Check unsuccessful"
})[stage];
export const group = ({stage}) => stage === "done" ? "Complete" :
  ["no","failed"].includes(stage) ? "Other path" : "In progress";
export const colors = {"In progress":"blue","Other path":"orange",Complete:"teal"};
export const step = (action, from, to) => ({
  DecodeError: "Malformed message",
  Gate: to.newMessage ? "newMessage" : "otherwise",
  Work: "proceed", Check: "check result",
  Finish: to.checked ? "pass" : "fail", Stop: "end",
})[action];
