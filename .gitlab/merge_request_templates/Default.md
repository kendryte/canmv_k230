<!-- Depends-On: rtsmart@%{source_branch} k230_rtsmart_lib@%{source_branch} k230_rtsmart_examples@%{source_branch} canmv@%{source_branch} -->
<!--
Use English for the MR title and description by default.
Select "Delete source branch" when creating the MR.
See CONTRIBUTING.md at the SDK root and, if present, src/rtsmart/mpp/.gitlab/guide.md.

For a single repository, leave the first line commented out. For related MRs:
1. Use the same source branch across repositories.
2. Uncomment the first line. Keep only affected code projects, using manifest
   names with a branch or full 40-character SHA. Put the same line first in
   every MR, including documentation MRs. Do not list documentation projects.
3. Merge dependencies first: drivers and kernel, libraries, examples and
   CanMV, then documentation. Keep each step buildable.
4. Remove merged branches from the remaining MRs and start new pipelines.
   Retrying a pipeline does not pick up edits to the description.
-->

## Commit Message

<!--
Use the MR title (type(scope): summary), a blank line and the final details.
Check the suggested message and explain what changed and why across all commits.
Use only the text inside this block as the squash commit message.
-->

```text
%{first_multiline_commit}
```

## Verification

<!-- List commands, board, results and untested cases. For docs, say what you checked. -->

## Impact

<!-- Note API, default, configuration or behavior changes, affected boards and any MRs that must merge together. Write "None" if there is no impact. -->
