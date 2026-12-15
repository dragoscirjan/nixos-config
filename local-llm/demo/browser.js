"use strict";

const form = document.querySelector("form");
const promptBox = document.querySelector("#prompt");
const output = document.querySelector("#messages");
const button = form.querySelector("button");
const statusLine = document.querySelector("#status");
const history = [];

function display(label, value) {
  const line = document.createElement("p");
  const name = document.createElement("strong");
  name.textContent = label + ": ";
  line.append(name, document.createTextNode(value));
  output.append(line);
  output.scrollTop = output.scrollHeight;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const content = promptBox.value.trim();
  if (!content || button.disabled) return;
  button.disabled = true;
  statusLine.textContent = "Waiting for the model…";
  const user = { role: "user", content };
  try {
    const response = await fetch("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: [...history.slice(-6), user] }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    display("You", content);
    display("Assistant", data.reply);
    history.push(user, { role: "assistant", content: data.reply.slice(0, 4000) });
    if (history.length > 6) history.splice(0, history.length - 6);
    promptBox.value = "";
    statusLine.textContent = "";
  } catch (error) {
    statusLine.textContent = error.message || "Chat request failed.";
  } finally {
    button.disabled = false;
    promptBox.focus();
  }
});
