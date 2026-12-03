---
description: Set the harness route for the current branch (user decision)
argument-hint: <route>
---

The harness hook handles `/harness-route $ARGUMENTS` itself. Its context line
tells you whether the route was set or why the command was ignored; relay that
line to the user. Do not change any route state yourself.
