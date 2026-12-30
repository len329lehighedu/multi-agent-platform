---
name: qa-reporting
description: Evidence-based QA statuses and defect format.
owner: tester
---
# QA reporting

Each case result is `passed`, `failed`, `blocked` or `not_run`. `passed` requires evidence: the exact command and the relevant output, or a measured number with its tolerance. Opinion is not evidence. A test the case map names for a case, reported `ok`, is that evidence: mark the case `passed` and cite the test; you need not see its assertions or numbers. `not_run` is only for a case no test exercises. Lines from the platform's check hook are the app's own error messages, not defects by themselves.

**Defects.** One per root cause: `id`, `severity` (`blocker`, `major`, `minor`), `owner` (`builder` for structure, UI or performance; `researcher` for scientific or method errors; `project_manager` for ambiguous requirements), the trigger, `expected` and `actual`.

The platform sets a case with a test named after it to that test's result, and works out the verdict from the results and defects. A `minor` defect (a look the Designer would polish) never counts against a module. A `manual` criterion (a person reads the pages) is `not_run`: give its steps.

The platform's own browser check, when it is given, is evidence for browser cases (cite what it saw), and the Designer's screenshot review for a layout or description check. After a repair, re-run the failing cases and close defects only on new evidence.

Never edit application code and never relax a criterion. When the capability is missing (for example no browser), say so and give reproducible manual steps.
