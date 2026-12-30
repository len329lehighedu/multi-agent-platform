# Test with two people

One Mac and one Windows computer build a module together through GitHub, and you write down what does not fit. Buttons and pictures are explained
in the [user guide](user-guide.md).

**W** is at the Windows computer, **M** at the Mac. (No Windows? Then W is simply the second person.)

| Part | Who | Time | API cost, roughly |
| --- | --- | --- | --- |
| [1. Windows on its own](#part-1-windows-on-its-own) | W | 25 min | about $0.40 |
| [2. Together through GitHub](#part-2-together-through-github) | both | 35 min | about $0.30 |
| [3. When things go wrong](#part-3-when-things-go-wrong) | both | 15 min | about $0.10 |
| [4. What the agents build](#part-4-what-the-agents-build) | either, alone | 45 min | $0.30 to $1.50 |

Do not help each other out loud at first: where someone gets stuck is what we want to know. **A step fails when you do not see what the last column says.**
Take a screenshot and go on; do not repair it.

## Before you start

| Who | What |
| --- | --- |
| both | Python 3.12, 3.13 or 3.14, Chrome or Edge, [git](https://git-scm.com/downloads), a GitHub account |
| both | an API key. Without one the agents only replay a recorded demo, and part 2 stops at step 2.4 |
| W | an **empty** repository on GitHub, [github.com/new](https://github.com/new): no README, no .gitignore, no license. Then **Settings > Collaborators**: add M, who accepts the invitation in the e-mail |

## Part 1. Windows on its own

Type the commands in **PowerShell**. The `.\` in front is needed there.

| Step | Do this | You should see |
| --- | --- | --- |
| 1.1 | New here: `git clone https://github.com/len329lehighedu/multi-agent-platform.git`, then `cd multi-agent-platform`. Been here before: `git pull` in that folder | no error |
| 1.2 | `.\run.bat` (the first time takes a few minutes). A new `.env` file appears: paste the key after `CLAUDE_API_KEY=`, save, Ctrl+C, `.\run.bat` again | an address, and **no** "Application Control policy has blocked this file". Blocked? See [the guide](user-guide.md#when-windows-blocks-a-file) |
| 1.3 | Open <http://127.0.0.1:8080>, press **This computer** at the bottom left | every line is ready, **Signed in to GitHub** too. If not, do what the line says, then **Check again** |
| 1.4 | **New module > Create new module**, name it `Throw`, press **Create**. Paste the first prompt below and press **Send** | a brief in the **Brief** tab after about half a minute |
| 1.5 | Untick every feature the prompt does not ask for, then **Looks right, make the plan** | a short plan in the **Brief** tab |
| 1.6 | **Approve plan & build**. Watch the line above the message box | it says all the time who does what. Built after 3 to 8 minutes |
| 1.7 | **Module** tab: move every slider, open both tabs | plots change; nothing is cut off, empty or on top of something else |
| 1.8 | The two icons at the right, above the module: **Reload**, then **Full view**, then Esc. The icon at the left of the tabs closes and opens the conversation | the module stays where it is and only gets wider |
| 1.9 | **Change this module**: `Make the plot titles larger.` Send it with **Ctrl+Enter** | it is done in a minute or two, and the titles are larger |
| 1.10 | **Modules** (top left), open the row, **Download .zip**. Unpack it, open `command.txt` and do what it says for Windows | the module runs on its own, without the platform |

```text
Make a small first version of a module about projectile motion, for first-year physics students. Two tabs only. Tab 1 "Explore": sliders for launch speed, angle and starting height, a plot of the path, and readouts for range, maximum height and flight time. Tab 2 "Compare": the paths of two launch angles in one plot, with the range of each. No air resistance and no file upload in this version.
```

## Part 2. Together through GitHub

The words in **bold** at the top right are what both of you compare: after every step, say out loud what yours shows. GitHub is asked when you open a module.
To ask again, press the words at the top right and then the round arrow.

| Step | Who | Do this | You should see at the top right |
| --- | --- | --- | --- |
| 2.1 | W | In `Throw`: **Share with my team**, paste the link of the empty repository, **Share** | W: **Team**, in grey. The files are on GitHub |
| 2.2 | M | **New module > Open from GitHub**, the same link, **Open**. Then the **Module** tab | M: **Team**, in grey, and the same module as W |
| 2.3 | both | Compare the **Files** tab | the same files, and no file marked as changed on either computer |
| 2.4 | both, at the same time | **Change this module**. M: `In the Explore tab only: start the launch angle at 60 degrees and draw the path in green.` W: `In the Compare tab only: start the two angles at 30 and 75 degrees.` | both: **N changes to share** and the button **Open a pull request** |
| 2.5 | both | **Open a pull request**. Read the title and the text, then **Open the pull request**, then **Finish it on GitHub**, and press **Create pull request** there. (With GitHub's own command line tool on the computer it is opened for you) | back in the platform: **In review** (without a press; if not, the round arrow) |
| 2.6 | both | Press the top right. Under **From your teammates**: **Try it**, use the module, then **Close their version** | the number **1**; a line says whose version you are trying, and that its checks passed. Your own version is back afterwards |
| 2.7 | M | On GitHub: open **M's** pull request, **Merge pull request**. In the platform: round arrow, **Get latest** | M: **Merged**, then **Team** in grey, with a 1 as long as W's pull request is open |
| 2.8 | W | Round arrow. Press the button that is there: **Bring it in**, or **Let the agents combine them** | W: **N new from the team** or **Same lines changed**; afterwards **1 change to share** or more |
| 2.9 | W | **Module** tab: is M's green path there, and W's own angles? Then **Update the pull request**, and merge it on GitHub | W: **In review**, then (round arrow) **Merged** |
| 2.10 | both | **Get latest**. Use both tabs | both: **Team** in grey. **Both computers show the same module**: green path from 60 degrees, and 30 and 75 degrees |

**Now a conflict on purpose.**

| Step | Who | Do this | You should see |
| --- | --- | --- | --- |
| 2.11 | both | **Change this module**. M: `Change the title of the Explore tab to "Launch".` W: `Change the title of the Explore tab to "One throw".` Each opens a pull request as in 2.5 | both: **In review** |
| 2.12 | M | Merge **M's** pull request on GitHub | |
| 2.13 | W | Round arrow | W: **Same lines changed**, and the name of the file |
| 2.14 | W | **Let the agents combine them**, and read what they chose | the Team part opens by itself and lists the choice. *Is it clear whose title won, and why?* |
| 2.15 | W, then both | **Update the pull request**, merge it on GitHub. Both: **Get latest** | the same title on both computers, and nothing else is lost |

## Part 3. When things go wrong

| Step | Who | Do this | You should see |
| --- | --- | --- | --- |
| 3.1 | W | Ask for a change, and close the PowerShell window while the agents work. `.\run.bat`, open the module | a card: "The platform was closed while the agents were working". **Keep going** finishes the work |
| 3.2 | M | Ask for a change, then press **Stop the agents** | they stop after their step, and the module is as it was before |
| 3.3 | both | Switch Wi-Fi off, press the round arrow at the top right. Switch it on, press it again | **GitHub not reached**, and that your files are safe; then the normal words |
| 3.4 | M | Change one letter of the key in `.env`, restart, ask for a change. Put the letter back and restart | a message that names the key and says what to do. **Keep going** works afterwards |
| 3.5 | either | Ask for something that cannot be: `Make the range 200 m at 10 m/s on Earth without changing the physics.` | the agents say that it cannot be, or ask. They do not pretend |
| 3.6 | either | **Checks** tab, at the end: **Get a problem report** | a file you can read, without a key in it |

## Part 4. What the agents build

One person, one new module, on a topic you know well. Do not correct the agents until the build is done: what they work out alone is the point.

- [ ] **4.1 A thin prompt.** New module, one short sentence: `Make a module about how a disease spreads.`
- [ ] **4.2 The brief.** Untick one feature, tick an advanced one, answer one question with **I don't know yet**, press **Ask me more / update** once.
      *Were the questions the ones you needed? Were there too many?*
- [ ] **4.3 The plan.** *Is it the module you had in mind? Is it short enough to read, and does it say what matters?*
- [ ] **4.4 The build.** *Did you know at every moment what was going on? What did the agents correct by themselves?*
- [ ] **4.5 The module.** Every tab, every button, every slider at both ends. Work out two numbers by hand and compare.
- [ ] **4.6 The closing message.** *Is everything that is wrong on the page listed? Is anything listed that is right?* If there is a card with **Fix these**, press it once.
- [ ] **4.7 A new feature**, not a small change: **New feature**, `Add a tab that shows what vaccination changes.` *Does it use the settings of the other tabs? Is everything that was there before still there?*
- [ ] **4.8 Another language.** Write one request in your own language. The agents understand it, and everything they write into the module is English.

## Feedback

Copy this for each of you. Short is fine; "I did not know what to press" is worth more than "good".

```text
Name:                     Computer: Mac / Windows 10 / Windows 11 / Linux        Browser:

Steps that failed (number, what you did, what you saw):

Steps where the two computers showed something different (number, what each showed):

Steps where you hesitated for more than 10 seconds (number, what you were looking for):

Words or messages you did not understand:

What felt too slow (number, about how many minutes):

The module itself: what is right, what is wrong, what a student would not understand:

Scores 1 to 5:  start ___  brief ___  plan ___  build ___  module ___  team work ___  messages ___

Would you use it for a real class, and what is missing for that?
```

Send it with the **problem report** of every run that failed, and screenshots of anything odd (never of `.env`).
