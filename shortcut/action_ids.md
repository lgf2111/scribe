# Shortcut action identifiers and parameter keys

Checked on 2026-11-25 against the Cherri compiler, https://github.com/electrikmilk/cherri
(cloned at commit `98d5191ae121`, dated 2026-11-22). Cherri is a third-party
compiler that writes real .shortcut files, so a key that Cherri emits is a key that Shortcuts accepts.
It is a strong reference but NOT ground truth: nothing here has been imported on a real iPad or Mac yet.
The ground truth is a shortcut exported from Shortcuts itself (see "Still unverified" below).

Every identifier starts with `is.workflow.actions.`. The generator is `make_shortcut.py`.

Cherri source files named below are in the repository: `actions/*.cherri` (action definitions),
`shortcutgen.go` (how values are written into the plist) and `shortcut.go` (condition codes).

## Actions used

| Shortcuts action | Identifier | Parameter keys we write | Source |
|---|---|---|---|
| Text | `is.workflow.actions.gettext` | `WFTextActionText` | `actions/basic.cherri` (`text`) |
| Set Variable | `is.workflow.actions.setvariable` | `WFVariableName`, `WFInput`, `WFSerializationType` | `actions_std.go` (`SetVariableIdentifier`), `shortcutgen.go` `makeVariableInput` |
| If / Otherwise / End If | `is.workflow.actions.conditional` | `GroupingIdentifier`, `WFControlFlowMode` (0 start, 1 else, 2 end), `WFCondition`, `WFInput`, `WFConditionalActionString`, `WFDate`, `UUID` (end only) | `shortcutgen.go` `makeConditionalAction`, `singleConditionParam`; codes in `shortcut.go` |
| Get File | `is.workflow.actions.documentpicker.open` | `WFGetFilePath`, `WFFileErrorIfNotFound` | `actions/documents.cherri` (`getFile`: "Get file from a path in the Shortcuts folder") |
| Get Text from Input | `is.workflow.actions.detect.text` | `WFInput` | `actions/text.cherri` (`getText`) |
| Get Dates from Input | `is.workflow.actions.detect.date` | `WFInput` | `actions/calendar.cherri` (`getDates`) |
| Current Date | `is.workflow.actions.date` | `WFDateActionMode` = `Current Date` | `actions/calendar.cherri` (`currentDate`) |
| Adjust Date | `is.workflow.actions.adjustdate` | `WFDate`, `WFAdjustOperation` = `Add`, `WFDuration` (quantity: `Magnitude`, `Unit` = `min`) | `actions/calendar.cherri` (`adjustDate`), `action.go` `makeQuantityFieldValue` |
| Format Date | `is.workflow.actions.format.date` | `WFDate`, `WFDateFormatStyle` = `Custom`, `WFDateFormat`, `WFTimeFormatStyle` = `None` | `actions/calendar.cherri` (`formatDate`, enum `dateFormats`) |
| Set Name | `is.workflow.actions.setitemname` | `WFInput`, `WFName`, `WFDontIncludeFileExtension` | `actions/basic.cherri` (`setName`) |
| Save File | `is.workflow.actions.documentpicker.save` | `WFInput`, `WFAskWhereToSave` = false, `WFSaveFileOverwrite` | `actions/documents.cherri` (`saveFile`) |
| Record Audio | `is.workflow.actions.recordaudio` | `WFRecordingCompression` = `Normal`, `WFRecordingStart` = `Immediately` | `actions/media.cherri` (`recordAudio`, enum `recordingStart`) |
| Get Network Details | `is.workflow.actions.getwifi` | `WFNetworkDetailsNetwork` = `Wi-Fi`, `WFWiFiDetail` = `Network Name` | `actions/network.cherri` (`getWifiDetail`, enum `wifiDetail`) |
| Get Contents of URL | `is.workflow.actions.downloadurl` | `WFURL`, `WFHTTPMethod` = `POST`, `WFHTTPBodyType` = `Form`, `WFHTTPHeaders`, `WFFormValues` | `actions/web.cherri` (`formRequest`) |
| Base64 Encode | `is.workflow.actions.base64encode` | `WFInput`, `WFEncodeMode` = `Encode`, `WFBase64LineBreakMode` = `None` | not checked against Cherri; verify on a device |
| Get Item from List | `is.workflow.actions.getitemfromlist` | `WFInput`, `WFItemSpecifier` = `First Item` | not checked against Cherri; verify on a device |
| Get Contents of URL (raw body) | `is.workflow.actions.downloadurl` | `WFHTTPBodyType` = `File`, `WFRequestVariable` | not checked against Cherri; verify on a device |
| Get Dictionary Value | `is.workflow.actions.getvalueforkey` | `WFInput`, `WFDictionaryKey`, `WFGetDictionaryValueType` = `Value` | `actions/basic.cherri` (`getValue`) |
| Replace Text | `is.workflow.actions.text.replace` | `WFInput`, `WFReplaceTextFind`, `WFReplaceTextReplace`, `WFReplaceTextCaseSensitive`, `WFReplaceTextRegularExpression` | `actions/text.cherri` (`replaceText`); not checked on a device |
| Trim Whitespace | `is.workflow.actions.text.trimwhitespace` | `WFInput` | `actions/text.cherri` (`trimWhitespace`) |
| Copy to Clipboard | `is.workflow.actions.setclipboard` | `WFInput`, `WFLocalOnly` = false | `actions/sharing.cherri` (`setClipboard`) |
| Show Notification | `is.workflow.actions.notification` | `WFNotificationActionBody`, `WFNotificationActionTitle` | `actions/basic.cherri` (`showNotification`) |
| Show Alert | `is.workflow.actions.alert` | `WFAlertActionTitle`, `WFAlertActionMessage`, `WFAlertActionCancelButtonShown` = false | `actions/basic.cherri` (`alert`) |
| Stop This Shortcut | `is.workflow.actions.exit` | (none) | `actions/basic.cherri` (`stop`) |

Every action that produces a value also carries `UUID` and `CustomOutputName`
(`shortcutgen.go` `attachReferenceToParams`).

## Condition codes (`WFCondition`)

From the `conditions` table in `shortcut.go`: `0` less than / is before, `2` greater than / is after,
`4` is, `5` is not, `100` has any value, `101` does not have any value.
We use 0, 4, 5, 100 and 101. Date "is before" being code 0 comes from Cherri's `<` operator on dates
(`tests/date-comparisons.cherri`). Single conditions use the flat form (`WFCondition` + `WFInput` + value keys),
which is what Cherri writes for a single condition (`shortcutgen.go` `conditionParams`).

## Value shapes (from `shortcutgen.go`)

- Variable reference: `{Type: "Variable", VariableName: "<name>"}`; the current date is `{Type: "CurrentDate"}`.
- Action output reference: `{Type: "ActionOutput", OutputUUID, OutputName}`.
- Whole-value input: `{Value: <reference>, WFSerializationType: "WFTextTokenAttachment"}`.
- Text with variables inside: `{Value: {string: "...￼...", attachmentsByRange: {"{pos, 1}": <reference>}}, WFSerializationType: "WFTextTokenString"}`.
- Conditional input: `{Type: "Variable", Variable: <WFTextTokenAttachment>}`.
- Dictionary parameters (headers, form values): `WFDictionaryFieldValue` holding `WFDictionaryFieldValueItems`;
  item `WFItemType` 0 = text, 5 = file; a file item's `WFValue` is a `WFTokenAttachmentParameterState`.
- Duration: `{Value: {Magnitude: "15", Unit: "min"}, WFSerializationType: "WFQuantityFieldValue"}`.
- Top-level keys: Cherri writes `WFWorkflowIcon`, `WFWorkflowClientVersion`, `WFWorkflowMinimumClientVersion`
  (900), `WFWorkflowImportQuestions`, `WFWorkflowTypes`, `WFWorkflowInputContentItemClasses`.
  We use client version `4033.0.4.3`, which Cherri lists for iOS/iPadOS 26.
- Signing command: Cherri runs `shortcuts sign -i <in> -o <out> -m people-who-know-me|anyone`
  (`signing.go`).

## Still unverified (cannot be confirmed from public sources)

1. **Save File destination.** Cherri's `saveFile` has a `WFFileDestinationPath` key, but its meaning (a folder,
   or folder plus file name) is not documented. We leave the key OUT, which should save into the Shortcuts
   folder under the item's own name (set by Set Name). If the files do not appear in iCloud Drive > Shortcuts,
   see TEST.md and MANUAL_BUILD.md step "Save File".
2. **Set Name and the file extension.** `WFDontIncludeFileExtension` is written `false` (Cherri's default) with a
   full file name such as `scribe_last.m4a`. Whether Shortcuts then names the file `scribe_last.m4a` or
   `scribe_last.m4a.m4a` is unconfirmed. Either way the shortcut still works; only crash recovery of the last
   recording could miss the file.
3. **Empty text counts as "no value".** The generator starts `Result` as an empty Text and tests "does not have
   any value". Expected to be true, unconfirmed on device.
4. **Date text round trip.** We write dates as `yyyy-MM-dd'T'HH:mm:ssXXX` and read them back with
   Get Dates from Input. Cherri confirms the keys but not that this exact text parses back. If it does not,
   crash recovery and the 15-minute cloud window do not trigger (the shortcut still works as a plain
   Mac-then-cloud dictation).
5. **Get Network Details name on iPadOS.** May return an empty name without Location permission. The generated
   shortcut guards for that (empty name is ignored).
6. **Whether a failing Get Contents of URL stops the whole shortcut** and how long the timeout is: from Apple
   developer forum statements, not Cherri.
7. **The generated file importing cleanly on iPadOS 26 / macOS 26.** Not tested; no Apple device was
   available to the builder. Import on the Mac first: Shortcuts on the Mac shows any broken action in red.
