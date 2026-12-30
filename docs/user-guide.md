# User guide

Module Foundry builds interactive teaching modules with you: you say what learners should see, and AI agents plan it, write the
code, test it and check it in a browser. You need no subscription, only an API key from your team lead. Several people can
build one module together through GitHub, the way software teams do.

- [Set up your computer](#1-set-up-your-computer) (once, about 15 minutes)
- [Build a module](#2-build-a-module)
- [Work on one module together](#3-work-on-one-module-together)
- [When something goes wrong](#4-when-something-goes-wrong)
- [Try it out with four people](#5-try-it-out-with-four-people)
- Only two of you, or a Mac and a Windows computer? Use [the two-person test](two-person-test.md), with a form for feedback

## 1. Set up your computer

You need:

| What | Why | Where |
| --- | --- | --- |
| Python 3.12, 3.13 or 3.14 (3.15 is too new: numpy is not ready for it) | runs the platform | [python.org](https://www.python.org/downloads/). On Windows tick "Add python.exe to PATH" |
| Google Chrome or Edge | the agents look at the finished module in it | probably installed already |
| Git, and a GitHub account | only for working as a team | [git-scm.com](https://git-scm.com/downloads) (Windows), `xcode-select --install` (Mac). GitHub Desktop is not enough: it keeps its git and its sign-in to itself |
| An API key | pays for the agents | from your team lead. It is like a password: never put it in a chat, a screenshot or a repo |

Then, in a terminal (on Windows: PowerShell):

```bash
git clone https://github.com/len329lehighedu/multi-agent-platform.git
cd multi-agent-platform
./run.sh
```

On Windows write `.\run.bat` instead of the last line (PowerShell needs the `.\`), or double-click that file. The first start takes a few minutes. It makes a file named `.env` in that folder: open it, paste
your key after `CLAUDE_API_KEY=`, save, stop the platform with Ctrl+C, and start it again. Open <http://127.0.0.1:8080>.

An amber line at the top that says there is no API key means the agents are not live: you would see a recorded demo, whatever you ask.

**This computer**, at the bottom left of the Modules page, lists what is ready and what is missing, for building modules and for working
with a team, and says how to get each thing. It opens by itself the first time something is missing. Go through it before you start, so that
nothing stops you halfway. `./run.sh --check` says the same in the terminal, also when the platform does not start.

**Later:** start it with `./run.sh`. To get the newest version of the platform, stop it, run `git pull`, and start it again.
Your modules and settings stay.

## 2. Build a module

### Say what you want

Press **New module**, choose **Create new module**, give it a name, and describe your idea. One sentence is enough: "a module about how
diseases spread, for my class".

Your module is already on this computer? Choose **Open a folder** and click your way to it, like in Finder or Explorer: modules are marked.
The folder stays where it is. **Upload existing module** makes a copy instead; a module that is not on GitHub yet can be shared from that copy.

### Go through the brief

The agents look into the topic and come back with a form, in about half a minute.

![The brief: features to tick and questions with a recommended answer](images/guided-setup.jpg)

- **Features:** tick what you want. Core ones are what the lesson needs; advanced ones make it deeper and take longer.
- **Questions:** the recommended answer is already chosen. Change what you care about and leave the rest. **I don't know yet** is a good
  answer: the agents explain the choice with your topic.
- **Ask me more / update** sends your answers and brings another round (three at most). The agents point out choices that do not fit
  together. **Looks right, make the plan** moves on.

This is the part worth your time. A clear brief is the difference between "a module" and *your* module.

### Read the plan, then let them build

The **Brief** tab shows the plan in short lines: what you will get, what the agents will test, and what is good to know. The agents work
from a longer one; **Checks** has the exact wording of each test when you open its line. Nothing is built until you approve. A build usually
takes 5 to 15 minutes and costs about $0.10 to $0.50. You can leave the page open and do something else; the blue line above the message
box says what the agents are doing. A new feature can be started when they are done: choose **New feature** in the message box.

The agents fix most of their own errors, so do not worry about red test results in between. You always get something to open. Three things may need you:

- **A question about a criterion**, when a number in the plan cannot be reached. They say what they measured and propose another.
- **The finished module.** Open the **Module** tab and use it as a learner would. The summary lists each feature you chose and how it was
  checked, and the plots whose size no test confirmed: look at those numbers yourself. You are the expert; the agents are not.

- **Something is not right yet.** A card lists it in plain words, and you can already use the module. Press **Fix these** (with a hint, if you
  know the right value), or **Keep it as it is**. A new feature or a change can also be undone.

The plan marks which numbers are our estimates. You can correct them before you approve it: **Change what counts as success**.

### Change it

Write in the box below the conversation. **Change this module** is for small things ("make the title larger", "start the slider at
0.5"). **New feature** plans first; use it for a new tab or a new idea. One thing at a time works best. You can also just ask something about the module.

**Download .zip**, under Modules, gives you the module on its own. It runs anywhere with `python3 flask_app.py`.

## 3. Work on one module together

The module lives in its own GitHub repo. Everyone has a copy on their computer, and nobody changes the shared version (`main`)
directly: you *propose* your work as a **pull request**, a teammate looks at it, and then it is merged.

```text
work/
  multi-agent-platform/     the platform, the same for everyone
  modules/
    regularization/         your copy of the module; the platform makes this folder
```

### Once per module

1. One person builds a first version (section 2).
2. On GitHub, that person creates a **new repository** and leaves it empty: no README, no .gitignore, no license.
3. In the platform they open the module, press **Share with my team**, and paste the link of the repository.
4. On GitHub, under **Settings > Collaborators**, they add the others, who accept the invitation in their e-mail.
5. Everyone else: **New module > Open from GitHub**, and paste the same link.

### For every piece of work

The top right of a shared module says what is new, with one button for the next step. Press the words to see who did what, and your
teammates' work. When it only says **Team**, there is nothing to do.

![The team part, opened, with a teammate's work waiting for review](images/team.jpg)

1. **Get latest.** Start from what the others finished. The top right tells you when there is something new.
   If two shared changes disagree, it says which checks fail. You can go on working, or press **Ask the Builder to fix it**.
2. **Prompt.** Add a feature or a change, and try the result.
3. **Open a pull request.** The title and the description are already written from what the agents did; read them, and untick files
   you do not want to send. GitHub opens with everything filled in: press **Create pull request** there.

   ![The pull request dialog](images/pull-request.jpg)

4. **Review.** Open the team part at the top right (the number is how many wait) and press **Try it**: the platform checks and runs your teammate's version without touching
   yours. On GitHub, the tab **Files changed** shows every line. Comment there, or press **Approve**.
5. **Merge.** Press **Merge pull request** on GitHub. Then everyone presses **Get latest**; the author goes back to the shared version.

### Working at the same time

- **Different features at the same time are fine.** Every tab and every page section is its own file, so two new tabs do not get in each
  other's way.
- **Tell each other who changes which existing tab.** Two people in the same tab is where conflicts come from.
- **Small pull requests, often.** One tab or one idea each. They are quick to review and rarely collide.
- **The shared version moved on while you worked?** The top right says so. **Bring it in** adds the new work to yours and runs the checks.
- **You both changed the same lines?** Nothing is lost and nothing is overwritten. **Let the agents combine them**: they work on a copy
  and run the checks, then your folder gets both parts together. Read the choices they list: a file one of you deleted and the other changed is
  kept, and of a picture you both replaced you get both. If some checks still fail, press **Ask the Builder to fix it**. Then try the module and
  update your pull request.

## 4. When something goes wrong

![A failure card](images/failure-card.jpg)

Your work is kept. In this order:

1. Read the card: it says what happened in plain words.
2. **Keep going.** The agents continue from where they stopped, not from the start. Most problems end here.
3. **Keep going with a hint**, if you know something they do not ("use fewer points", "the data is in seconds").
4. Still stuck? Press **Get a problem report** (also at the end of the **Checks** tab, for any run) and send the file to whoever is helping you. It holds the last steps, the error and the
   versions, and no key or password.

| You see | Do this |
| --- | --- |
| The key was rejected | Check `CLAUDE_API_KEY` in `.env`: no spaces, nothing missing. Then stop and start the platform |
| No credit left, or the spending limit was reached | Ask your lead. After it is raised, start the platform again and press Keep going |
| The platform was closed while the agents were working | Press Keep going |
| "Port in use" | The platform may already be running in another window. Or start it with `./run.sh --port 8090` |
| GitHub did not let you in | Press **This computer** at the bottom left of the Modules page: it signs you in or says how. Check also that you accepted the invitation to the repo |
| Git does not know your name yet | **This computer** shows the two lines to type |
| "The team also changed ..., where you have a change that is not shared yet" | Open a pull request with it first. Your other unshared files do not stop Get latest |
| "... could not be replaced: another program may have it open" | Close the file (Excel, for example) and press the button again. Your folder is as it was |
| Your pull request was closed without merging, and you want to start something else | In GitHub Desktop choose **Current branch**, then **main** (or type `git switch main` in the module's folder). Then press Get latest. Your old work stays on its branch |
| A merged pull request broke the shared version | Get latest and press **Ask the Builder to fix it**. If someone pressed **Revert** on GitHub, press **Revert** on that new pull request too and merge it, then get latest and repair |
| The module's checks fail, so nothing was shared | Ask the agents: "the checks fail, fix them". Points a build left open can be shared after you confirm |
| A plot is empty or a number looks wrong | Say so in the box, as precisely as you can: which tab, what you did, what you expected |

### When Windows blocks a file

"An Application Control policy has blocked this file" is Windows 11 protecting the computer (**Smart App Control**, or a rule of your school or
company): it does not know one of the program files that Python packages carry. Your key and your request are fine.

1. Stop the platform, run `git pull` in its folder, start it with `.\run.bat`, open the run and press **Keep going**. The platform works around the
   file this was first seen with (`jiter`), so nothing has to be switched off for it.
2. Still there? Run `.\run.bat --check`: it names each package this computer refuses to load. Without pandas or scikit-learn the agents build with what
   is left; without numpy or Bokeh no module can run. Send the list with the problem report.
3. Smart App Control has no exception for a single program. Switching it off lowers the protection against every other program too, so that is your own
   decision (on a school or company computer: theirs). Another computer is the safer way.

## 5. Try it out with four people

About an hour and a half, and about $1 to $2 for all four together. Pick a topic you know, so you can tell whether the module is
right. Write down everything that confuses you, even for a moment: that is the point of this test.

| Step | Who | What | Expected |
| --- | --- | --- | --- |
| 1 | all | Set up (section 1), run `./run.sh --check` | everything ready; no amber line in the console |
| 2 | A | Create a module from **one short sentence**. Answer one question with "I don't know yet" and press **Ask me more** once | the second round explains it with your topic |
| 3 | A | Approve the plan, wait for the build, use every tab | works; the numbers make sense to you |
| 4 | A | Share it: empty repo, **Share with my team**, invite the others | the files are on GitHub |
| 5 | B, C, D | **Open from GitHub** with the same link, open the **Module** tab | the same module as A |
| 6 | B, C, D, at the same time | B: a **new tab**. C: another **new tab**. D: a change **inside an existing tab** | each is built on their own computer |
| 7 | B, C, D | Open a pull request each | three pull requests on GitHub, with readable text |
| 8 | A | Open the team part at the top right, **Try it** for each, then comment or approve on GitHub | their version runs; A's own is untouched |
| 9 | A | Merge B's, then C's, then D's on GitHub | GitHub says "able to merge" for each. If not, its author presses **Bring it in** first |
| 10 | all | **Get latest**, use every tab | all three features are there and everyone sees the same |
| 11 | A and B, on purpose | Both change **the title of the same tab**, each to something else, and open a pull request. Merge A's | B sees **Same lines changed** at the top right |
| 12 | B | **Let the agents combine them**, look at the choices, update the pull request | nothing lost; the checks pass |
| 13 | C | During a build, close the terminal. Start the platform again, press **Keep going** | the build goes on |
| 14 | D | **Get a problem report** from any run and read it | understandable; no key in it |

For each step note: did it work, how long it took, where you hesitated, and what you expected instead. Add the problem report when
something failed.
