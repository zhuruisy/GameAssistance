# GameAssistance

Guidance for AI coding agents working in this repository.

## The goal

Build a **game assistant**: desktop software that keeps you company while you play.

It watches the window of the game you are currently playing (through screen
capture or screen recording), uses what it sees as part of its information,
and then talks back to you. What it says can be:

- **Suggestions** — practical advice about what is happening in the game.
- **Companionship** — reactions that feel like a friend watching along,
  such as telling you that you did really well.
- **Normal conversation** — just chatting, with the game as shared context.

That is the big picture and the ideal end state. How to get there is still open.

## The nature of this project

This is a side project. Much of the functionality is experimental, and learning
along the way is part of the point. Expectations are modest:

- Prefer the simplest thing that works over a polished or general solution.
- It is fine to try something, find out it does not work, and throw it away.
- Take small steps so each one is easy to understand and easy to undo.

## How we work together

- The agent writes most of the code in this project.
- After every change, the agent explains **where** the change was made (which
  files and which parts) and **how** it works, so the user learns as the
  project grows. Do not leave changes unexplained.

## Current status

Empty scaffold. Nothing technical has been decided yet: not the language, the
capture method, the AI model, or the interface. Decide these with the user
before building on them, and record the decisions here as they are made.
