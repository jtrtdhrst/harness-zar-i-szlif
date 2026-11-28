# Native GitHub branch lifecycle

Use one feature branch per task and a pull request targeting `main`. GitHub repository setting `delete_branch_on_merge=true` automatically removes eligible head branches after merge. Keep required checks and branch protections enabled. Do not implement a separate cleanup controller. For historical branches, verify the exact head SHA, merged PR provenance and absence of active dependent PRs before deletion.
