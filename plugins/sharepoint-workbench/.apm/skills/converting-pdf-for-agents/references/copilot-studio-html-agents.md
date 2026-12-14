# Consuming Published HTML Sites in Copilot Studio & Teams

Field-verified guidance for grounding Microsoft Copilot Studio agents on static B.C. Design System HTML5 manual sites published with `scripts/Publish-PdfHtmlSite.ps1`.

## Contents

- [HTML-folder indexing and scope](#html-folder-indexing-and-scope)
- [Instruction rules for converted HTML](#instruction-rules-for-converted-html)
- [B.C. Design System Teams Markdown template](#bc-design-system-teams-markdown-template)
- [Teams testing and OnError customization](#teams-testing-and-onerror-customization)

## HTML-folder indexing and scope

- **Fast deep page-level citations**: Topic-per-page HTML5 under `SitePages/...` typically indexes in SharePoint Search within ~30 seconds after major check-in (`checkInAs: published`), producing deep `[1]` topic-page citations in Teams instead of forcing users to download a monolithic PDF.
- **Keep within the 4-URL `SharePointSearchSource` limit**: Classic Copilot Studio `SharePointSearchSource` knowledge nodes accept at most 4 URLs per node. Point either to one shared parent folder (for example `SitePages/Manuals/Civil`) or up to 4 division subfolders.
- **Avoid duplicate manual trees**: Remove archived, staging, or duplicate manual subfolders from the indexed `SitePages/...` tree so search snippets do not split authority or cite outdated topic files.

## Instruction rules for converted HTML

Every page built by `convert_pdf.py --format html` shares a common chrome shell (`nav.toc`, breadcrumb trail, prev/next pager, and `index.html`). Configure `agent.mcs.yml` instructions explicitly:

- **Exclude navigation chrome from evidence**: Instruct the agent never to treat or quote the left `Contents` sidebar, breadcrumb trail, `index.html` topic cards, or Previous/Next navigation links as grounded content, because those elements list sibling topic titles on every page.
- **Handle SharePoint Search snippet truncation honestly**: Search results often return partial page snippets rather than the full HTML topic. Require a **Where I could be wrong** section (2 review/uncertainty bullets) so partial or truncated snippets lower the confidence score and flag gaps explicitly instead of guessing missing steps or exceptions.
- **Lock down grounding boundaries**: Set `webBrowsing: false` and `useModelKnowledge: false`, and explicitly prohibit Email, Meetings, Chats, and People graph access in system instructions so answers rely strictly on the published SharePoint manual pages.

## B.C. Design System Teams Markdown template

Microsoft Teams strips inline HTML and inline CSS (such as `#013366`, `#FEF8E8`, or `#F8BB47`) in generative text responses, and custom background fills require an Adaptive Card topic. For fast, readable generative text replies aligned to B.C. Design System hierarchy without inline HTML/CSS or emojis, embed this literal Markdown template block inside `agent.mcs.yml`:

```markdown
> **WARNING:** Confirm time-sensitive filing deadlines, fee schedules, and statutory exceptions against the authoritative manual page before taking formal action.

---

### Part A - Direct Answer & Procedure

- **Summary rule:** <Concise direct answer grounded strictly in cited topic text [1].>
- **Required steps:** <Actionable procedural steps, form names, or eligibility criteria [1][2].>
- **Exceptions or conditions:** <Documented caveats or cross-references from the retrieved snippet.>

> **Part B - Important Callout & Record Note:** <Highlight critical edge cases, statutory caveats, or limitations found on the cited page.>

---

### Where I could be wrong

- **Search snippet scope:** SharePoint Search returned excerpts rather than the entire manual section; adjacent subsections may modify this rule.
- **Jurisdiction / form currency:** Verify effective dates or recent updates in the source topic page [1] if local practice varies.

> **Confirm with your Manager or Supervisor** before acting on borderline interpretations. | **Confidence score:** <High / Medium / Low - brief reason based on snippet completeness>
```

Formatting rules for the template above:

- Use plain UTF-8 Markdown only: no inline `<div style=...>`, `<span>`, hex color attributes, or emojis.
- Use `>` blockquotes for the top `WARNING` Alert Banner, the `Part B` Callout, and the closing confirmation/confidence footer box, separated by `---` horizontal rules.
- Keep `Part A` bullets with bold lead-ins and limit uncertainty notes to two scannable bullets.

## Teams testing and OnError customization

- **Test delegated SharePoint knowledge in 1:1 Teams chats**: Delegated user SharePoint permissions require a 1:1 Teams chat (not group chats or channel mentions). After republishing in Copilot Studio, send `start over` and confirm `Yes` so cached conversation state picks up the updated instructions and index.
- **Friendly `OnError.mcs.yml` for end users**: Customize `topics/OnError.mcs.yml` so the `elseActions` branch checks `System.Error.Code = "ContentFiltered"` and returns a plain-language rephrase prompt instead of leaking raw error codes or conversation IDs to end users, while leaving `InTestMode = true` verbose for makers during testing:

```yaml
kind: AdaptiveDialog
beginDialog:
  kind: OnError
  id: main
  actions:
    - kind: ConditionGroup
      id: conditionGroup_onError
      conditions:
        - id: cond_testMode
          condition: =System.Conversation.InTestMode = true
          actions:
            - kind: SendActivity
              id: sendActivity_testError
              activity: "Maker debug - Code: {System.Error.Code} | Conversation: {System.Conversation.Id} | Message: {System.Error.Message}"
      elseActions:
        - kind: ConditionGroup
          id: cond_contentFiltered
          conditions:
            - id: cond_filteredCode
              condition: =System.Error.Code = "ContentFiltered"
              actions:
                - kind: SendActivity
                  id: sendActivity_rephrase
                  activity: "I could not answer that phrasing due to content filtering. Please rephrase your question using specific manual terms or topic names."
          elseActions:
            - kind: SendActivity
              id: sendActivity_genericUser
              activity: "Something went wrong while checking the manual. Please try `start over` or ask again with a specific topic name."
```
