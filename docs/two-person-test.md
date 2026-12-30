# Test with two people

Two people build one real module together through GitHub, and write down what it was like. About 90 minutes and $1 to $2 in all.
Buttons and pictures are explained in the [user guide](user-guide.md).

**A** starts the module. **B** joins it. Do not help each other out loud at first: where someone gets stuck is what we want to know.

## Before you start

| Who | What |
| --- | --- |
| both | Python 3.12, 3.13 or 3.14, Chrome, [git](https://git-scm.com/downloads), a GitHub account |
| both | an API key. Without one you can still open, try and review a module, but the agents only replay a recorded demo |
| both | `git clone https://github.com/len329lehighedu/multi-agent-platform.git`, `cd multi-agent-platform`, `./run.sh` (Windows: `run.bat`) |
| both | paste the key into `.env`, stop with Ctrl+C, `./run.sh` again, open <http://127.0.0.1:8080> |
| both | **This computer**, at the bottom left of the Modules page, says "ready" |
| A | an **empty** repository on GitHub for the module (no README, no .gitignore, no license), with B added under Settings > Collaborators |

## The short version: a small module, then one tab each

About 45 minutes and $1 in all. Paste the prompts as they are. We ran exactly these, with real agents, and step 7 did happen.

1. **A: make a small first version.** New module > Create new module, and paste:

   ```text
   Make a small first version of a module about projectile motion, for first-year physics students. Two tabs only. Tab 1 "Explore": sliders for launch speed, angle and starting height, a plot of the path, and readouts for range, maximum height and flight time. Tab 2 "Compare": the paths of two launch angles in one plot, with the range of each. No air resistance and no file upload in this version.
   ```

   In the brief, **untick every feature this text does not ask for** (the agents suggest a few). Then **Looks right, make the plan**, read the plan, approve it.
   The build takes 3 to 6 minutes.
2. **A: share it.** **Share with my team**, with the link of the empty repository.
3. **B: join.** New module > **Open from GitHub**, the same link. Use both tabs.
4. **Both at the same time: New feature**, each on their own computer.

   A, the Explore tab:

   ```text
   In the Explore tab only: add air resistance. A slider sets how strong the drag is, and the path without air stays visible as a dashed line. Do not change the Compare tab.
   ```

   B, the Compare tab:

   ```text
   In the Compare tab only: let the learner choose Earth, Moon or Mars for each of the two throws, and show a small table with range, maximum height and flight time for both. Do not change the Explore tab.
   ```

5. **Both: Open a pull request.** Read the title and the text before you send it.
6. **B looks at A's work** (the team part at the top right > **Try it**), then A's pull request is merged on GitHub.
7. **B's pull request probably cannot be merged now.** The tabs are separate, but both of you changed the calculations they share. This is normal:
   B presses **Let the agents combine them** (seconds), reads what was decided, uses both tabs, and presses **Update the pull request**.
8. **Merge B's pull request** on GitHub. **Both: Get latest.** Both of you now see air resistance and the planets.

To see a harder case, let both change the same thing. A: `Change the title of the Explore tab to "Launch".` B: `Change the title of the Explore tab to "One throw".`

Then fill in the [feedback](#feedback). The parts below are the full test.

## Part 1. One person (A, 25 minutes)

- [ ] **1. Start.** `./run.sh --check` says everything is ready. There is no amber line in the console.
- [ ] **2. A thin prompt.** New module > Create new module, with one short sentence: `Make a module about how a disease spreads.`
- [ ] **3. The brief.** Untick one feature, tick an advanced one, answer one question with **I don't know yet**, press **Ask me more / update** once,
      then **Looks right, make the plan**. *Were the questions the ones you needed? Were there too many?*
- [ ] **4. The plan.** Read it before you approve it. *Is it the module you had in mind?*
- [ ] **5. The build.** Watch it, or do something else. *Did you know at every moment what was going on?*
- [ ] **6. The module.** Use every tab and every button as a student would. Check two numbers you can work out yourself.
- [ ] **7. The summary.** Every feature you ticked is there, with how it was checked.
- [ ] **8. A small change.** Change this module: `Make the plot titles larger.`

## Part 2. Together (45 minutes)

- [ ] **9. Share** (A). **Share with my team**, paste the link of the empty repository. The files are on GitHub.
- [ ] **10. Join** (B). New module > **Open from GitHub**, the same link. The Module tab shows the same module.
- [ ] **11. Two features at the same time.** Both use **New feature**, each on their own computer:
      A: `Add a tab that shows what vaccination changes.` B: `Add a tab that compares two values of R0 side by side.`
- [ ] **12. Pull requests** (both). Read the title and description before you send them. *Would a stranger understand them?*
- [ ] **13. Review** (each the other's). Open the team part at the top right, **Try it**, use the new tab, then comment or approve on GitHub. Your own version is untouched.
- [ ] **14. Merge.** Merge A's pull request, then B's. If GitHub refuses the second, B follows what the top right says (**Bring it in**, or
      **Let the agents combine them**), then updates the pull request.
- [ ] **15. Get latest** (both). Both new tabs are there, and both of you see the same module.
- [ ] **16. A conflict on purpose.** Both change the title of the **same tab**, each to something else, and open a pull request. Merge A's.
      B presses **Let the agents combine them** and reads the choices. *Was it clear whose version won, and why?*

## Part 3. When things go wrong (15 minutes)

- [ ] **17. Close the terminal during a build** (B). Start again with `./run.sh`, open the module, press **Keep going**.
- [ ] **18. A wrong key** (A). Change one letter of the key in `.env`, restart, ask for something. *Does the message tell you what to do?* Put it back.
- [ ] **19. A problem report** (either). **Get a problem report** from any run and read it. There is no key in it.
- [ ] **20. A prompt in another language** (either). The agents understand it, and everything they write is English.

## Feedback

Copy this for each of you. Short is fine; "I did not know what to press" is worth more than "good".

```text
Name:                     Computer: Mac / Windows / Linux

Steps that did not work (number, what you did, what you saw, what you expected):

Steps where you hesitated for more than 10 seconds (number, what you were looking for):

Words or messages you did not understand:

What felt too slow (number, about how many minutes):

The module itself: what is right, what is wrong, what a student would not understand:

Best part:                     Worst part:

Scores 1 to 5:  start ___  brief ___  plan ___  build ___  module ___  team work ___  messages ___

Would you use it for a real class, and what is missing for that?
```

Send it with the **problem report** of every run that failed, and screenshots of anything odd (never of `.env`).
