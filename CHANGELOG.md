# Changelog

Notable changes to millwork. From 1.0 on, a change that breaks an app comes
in a minor release, under "Breaking changes", and the old spelling works and
warns for at least one minor release first. Before 1.0 the API moved between
minor versions, and a release says so here when it did.

## 1.0.0

### Breaking changes

- **Four keywords have new names.** The old ones work until 1.2 and warn.
  `ui.Input` and `ui.Textarea` take `read_only=` for `readonly=`, as
  `ui.Form` does. `ui.Grid` takes `columns=` for `cols=`, `ui.Split` takes
  `orientation=` for `direction=`, and `auth.Auth` takes `expires_after=`
  for `session=`. A test that reads the prop of a component reads it by
  the new name.
- **Handlers that got a dict get an object.** `on_click` of a chart gets a
  `ui.ChartClick`, or a `ui.SliceClick` from a pie, `on_filter` of a table
  a `ui.TableFilter`, and `on_reject` of a file upload a
  `ui.RejectedFile`. `point.x` is the way to read one, and `point["x"]`
  works until 1.2 and warns, as do `in`, `get`, `items` and `dict(point)`.
  It is no dict to `isinstance`, `match`, `json.dumps` or `==`, for which
  `model_dump()` gives one. In a test, `page.event` with a payload of
  another shape raises.
- **`on_action` of a table gets a `ui.RowAction`, and `on_sort` a list of
  `ui.ColumnSort`.** They were lists. They have names now, `action.key` and
  `sort.column`, and are still taken apart as before, as in
  `action, key = payload`. They are tuples, and equal to a tuple and not
  to a list.
- **A yes-or-no question has the role `alertdialog`.** That is the window
  of `s.confirm` and of `confirm=` on a button, a menu item or a row
  action, and a screen reader reads out its text as it opens. A browser
  test that finds it by the role `dialog` looks for `alertdialog` now. A
  `ui.Dialog` of the app's own is a `dialog` as before.
- **A number field of a form that is given `choices` is a select.** It
  stayed a number input and showed none of them, where a text field became
  a select. A number that is none of the choices is refused on submit, and
  an optional field needs a choice for `None` to be emptied.
  `overrides={"/field": {"widget": "number"}}` keeps the input.

- **No page allows `eval` any more.** An app with a `components/` folder had
  it in its security policy, for custom components to run. They run without
  it now, and are written as they were. A component that uses `eval`,
  `new Function` or WebAssembly itself, or loads a library that does, needs
  it allowed by the app, as in
  `App(csp=mw.DEFAULT_CSP.replace("{scripts}", "{scripts} 'unsafe-eval'"))`.
- **A row wraps on a phone.** Below 768 pixels a `ui.Row` of texts,
  buttons, fields, badges and the like goes on to a next line when it is
  full, where it ran off the page before. One that has room is as it
  was, as is one that holds a card or another box, and nothing changes
  on a wider screen. `wrap=False` keeps a row on one line. In a test, a
  row that says nothing about `wrap` no longer has `False` for it in its
  `props`.
- **The light theme's `warning` is a darker amber**, `oklch(0.54 0.118 68)`,
  with a contrast of 5.2 to 1 on white where it was 2.8, and
  `warning-foreground` is white to go with it. A theme with a `warning` of
  its own keeps that. One that sets a pale `warning` alone now has white
  text on it, and sets a dark `warning-foreground` as well.
- **A text that a handler turned down goes back.** An `Input`, a
  `Textarea` and a `NumberInput` with `value=` and `on_change` show
  Python's value again once the keyboard leaves them. They kept what was
  typed. A handler that keeps the text somewhere other than where `value=`
  reads it now sees the field go back. It stores the text there as well,
  or the field takes `default=`. A text is not taken away when the handler
  raised, or while a task it started is still running.
- **The reasons a sign-in is refused are the theme's.** They were fixed
  English, and are strings that start with `sign_in_` now. Some are worded
  anew, for a test that reads the `reason` of `/_mw/auth/login`.
- **`page.select` in a test raises for a key that no row has.** The handler
  ran with an empty list.
- **A press is checked again when its turn comes.** One that waits behind
  another handler is dropped when that handler has disabled or hidden its
  button, taken it off the page or gone to another page. The second click
  of a double click on a slow button ran the handler again, so an order was
  paid twice and a button that creates something and opens it created two.
  A handler that asks a question asks it once. Two quick presses on a
  button that stays as it is still both count.
- **An upload belongs to the page it was chosen on.** It stops when the
  person goes to another page before it is done, and nothing of it is
  kept. It went on, and when the next page had an upload by the same key,
  that page's `on_upload` got the file, so one for the first order was put
  with the second. The same page with another query is no other page, and
  the header, a sidebar and an assistant go with every page and keep their
  uploads.
- **A `FileRef` has the name the file had.** `R&D's plan, v2.txt` became
  `R_D_s plan_ v2.txt`, and a name in Hindi or Thai lost its vowel signs.
  Only what a name cannot hold on one system or another is a `_` now, such
  as `/` and `:`, and characters nobody sees. So a name can hold a quote, a
  `$` or a `;`, for an app that puts one in a command or a statement.
  `ref.path` is as plain as it was.

- **The `on_submit` of a form given to `s.ask` runs.** It was passed over.
  It runs before the question is answered, and when it raises
  `ui.FormIssues` the question stays open with what is wrong. `on_cancel`
  of the form and `on_close` of a dialog run as well.
- **A `link` column opens a page of the app where it is.** It opened a new
  tab, and with that a new session, where `ui.Link` stays in the one there
  is. A link to another site opens a new tab as before.
- **A text field with a star does not take an empty text.** A field like
  `name: str`, without a default, was marked as required and saved empty.
  One that may stay empty has a default, as in `name: str = ""`, or
  `overrides={"/name": {"required": False}}`. A star is now only at a field
  that has to be filled in. A switch, a slider, a list, tags, checkboxes and
  a field that can be `None` had one and were saved without.
- **`ui.Form` has no `dense=` any more.** It did nothing. A form that is
  given it raises, so take it out.
- **What a number in a form takes is said by the server.** The browser
  refused some numbers first, in words of its own and counting its steps
  from the lowest value, so a field from 1 in steps of 5 could not be saved
  at all. A `step` in `overrides` is how far an arrow goes. A number that
  has to be a multiple of something says so in the model, with
  `multiple_of`.
- **A press on the day a `ui.DatePicker` holds keeps that day.** It emptied
  the picker, also a required one. `clearable=True` gives a picker a button
  to empty it.
- **A `ui.DatePicker(range=True)` begins a new range with the first press.**
  The second one ends it, and only then is `on_change` called. A press
  moved one end of the range there was, so a later start could not be
  given, and `on_change` got a range of one day on the way.
- **A number field is a text field to the browser.** It takes a number as
  the theme's `locale` writes one, in any browser. An English browser left
  out the comma of 12,5 and made it 125. Once the keyboard has left it, the
  field shows how the number was read. The arrow keys still go a step up
  and down, and the two small arrows at its end are gone.
- **A `Decimal` in a form is a number field.** It was a line of text, which
  refused 12,50 in an app that writes numbers that way and took 1.250 for
  1.25. It has its limits, and keeps the digits that were typed.
- **A choice goes back to its default when its session is lost.** A tab that
  was away for longer than `session_grace`, or while the server was started
  again, gets a new session, and a switch, a select, tabs or another control
  with a `default` and an `on_change` starts over with it. It stood as it was
  while Python knew nothing of it, so a switch could say something else than
  the list under it. A field with a `default` keeps the text that was typed.
- **`s.navigate` to another site raises.** It showed "Page not found". A
  link or a button with that `href` leads there.
- **The filter of a percent column takes the number that is shown.** 80 is
  80%, as in a cell that is typed over, and `on_filter` gets 0.8 for it. It
  took 0.8 for 80% and passed on what was typed.

### Bug fixes

- A tab that comes back to a new session, after a long sleep or a restart
  of the server, says when something the person did last may not have come
  through, and shows a text that was sent off, to be typed again. It dropped
  both without a word.
- A tab that was away while someone else signed in at the same browser loads
  its page again. It showed the name and the unsaved text of the one before
  them, and saved that text as theirs.
- Going back after signing out and in again ends on a page of the app. With
  a second tab open it could end in a redirect without end.
- A table that is wider than the sheet it is printed on takes more lines for
  a row, and its menus and unused sort arrows stay off the paper.
- `on_change` of a text field fires while someone types without a pause as
  well, at least once in four times `debounce_ms`, and when the page is
  closed or a phone puts it away. It waited for a pause, however long that
  took, and a reload before it lost everything.
- Text that could not be handled is shown in a notice, with a button to copy
  it. It was gone without a word when its page or its field went while someone
  typed, when a colleague's change closed the field, and when the server
  restarted before it had dealt with an entry.
- An entry that was sent as its page was being left does not turn up in the
  field of the same name on the next page.
- A picture or a file that is gone keeps nothing back. From the moment one
  could not be loaded, what was typed and pressed while the line was away was
  lost each time.
- A read-only `ui.Input` and `ui.Textarea` take no text. Enter ran their
  `on_submit`, and a tab that was tampered with could send them a text. What
  someone typed just before the field turned read-only is shown to them.
- A field with `clear_on_submit` stays empty when its handler disables it. What
  was sent came back in it.
- The second of two quick presses on a button in the header that goes to
  another page is dropped on a slow line as well. It counted on the next page.
- A `ui.Button(form=)` outside its form is greyed while the form is saved, as
  the form's own button is.
- A text of one's own in a `ui.Combobox` stays while it is typed when someone
  else changes the value.
- The browser asks before a page is loaded again with an entry on it that
  waits for the line.
- A press with `confirm=` is looked at again once the question is answered. The
  handler ran for a button that was disabled or gone by then.
- A form that was sent as its session was lost says so. It looked as it does
  after it was saved.
- A form that is saved twice with a cut of the line in between keeps its button
  off until the second save is answered. It could be sent a third time.
- A field that is stored as it is typed goes on from what was stored when its
  session is lost.
- What someone goes on typing is not replaced by what they typed before. That
  happened as the line came back after more than half a minute, or went again
  just then.
- A date with a time in a form is chosen from the calendar, with a field for
  the time beside it. The browser's own field went by the browser's language,
  so 03/04 was another day than the date beside it said.
- A tag with a comma in it stays one tag when another one is added. It
  stands between quotes in the field.
- A page that is open to everyone goes on as a visitor's when the person who
  is signed in there signs out elsewhere. It said that it had ended, and
  stood still.
- A tab and its duplicate each have a session of their own after a reload.
  They took it from each other in turn.
- The number of digits, a multiple, and a date in the past or the future that
  a form refuses are told in the theme's words. They were in English.
- The cross of a `ui.Select` with `clearable=True` stands beside its arrow.
- A field whose handler takes the spaces off its text leaves the one at the
  end for as long as someone types. The next word was joined to it.
- A `ui.Sidebar(open=)` opens and closes on a phone as Python says, and tells
  Python when the person closes it there.
- What is typed in a `ui.Combobox` takes the place of what it holds. It was
  put behind it, and `allow_custom` took the two for one.
- The composer of a chat fits a phone with commands and a paperclip, and
  says why a file was refused on a line of its own.
- "Reconnecting" shows over an open sheet or question, and on a phone at the
  top, where it covers no button.
- A draft that was begun in a session that has ended can be saved. It is
  laid over the form as it is now, and the person looks it over and saves
  again. Every save was refused until the page was loaded again, which lost
  the draft, and it still is when both sides changed the same list.
- A row that is added to a form or taken out of it, and a file that has just
  arrived in it, stay when that happens in the same moment as another change
  or as the page is drawn again. One of the two was lost.
- A file that went with its session is asked for again. A form was saved
  without it while it showed the file, and a chat message was sent without
  its attachment.
- A text or number field keeps what is typed in it when its value changes
  elsewhere. The new value took its place, and the rest of the typing was
  put behind that.
- What is typed in a cell of a table is for its own row. When someone else
  removed that row, the rest of the typing opened the cell of the row next
  to it and Enter saved it there. A row that goes to another page of the
  table takes the table with it while its cell is open.
- A filter of a list in a table goes on showing what was chosen when the
  last row that had it changes.
- `s.query` in a handler is that of the address the page is on its way to,
  so three filters that are ticked in a row each count. One was lost while
  the page before it was still connecting.
- Going back after signing out shows no page of the one who was signed in,
  and no name or password that was typed in the login page.
- An event that a component of the app's own calls `mark` or `show` arrives.
- A row of a `ui.Sortable` that lies in a marked text can be dragged.
- A chart fits the sheet it is printed on. Its last part was cut off.
- `ui.Sidebar(side="right")` is at the right, with the page beside it. In
  the dark, a primary button in a sidebar has the color it has elsewhere.
- A form with a `SecretStr` keeps the secret when something else in it is
  saved. It was replaced by the asterisks it is shown as.
- A model inside a form shows what the model has for a field that `initial`
  leaves out, and so does an optional one. A switch stood off and was saved
  on.
- Ticks that follow each other quickly all count, in a `ui.CheckboxGroup`,
  a `ui.ToggleGroup`, a `ui.MultiSelect` and the rows of a `ui.Table`. The
  second one took the first one back when it came before Python had
  answered.
- A field of `Decimal | None` can be emptied, an optional date keeps its
  `min_date` and `max_date`, and `Literal["a"] | None` is a choice.
- A date with a time in a time zone stays in it when it is changed.
- A union in a form can go by numbers and by several tags for one model,
  and an issue on a field with the name of a tag stands at that field.
- A line or area chart whose values differ by no more than their rounding
  is drawn. It kept the browser tab busy for good.
- A reading with a gap on both sides is a dot in a line or area chart. It
  was not drawn at all.
- With `by=`, the values of `x` stand in the order of the series, also when
  the first one has a gap, and `emphasis` can name a series that has no
  rows today. The page failed.
- A column of `Decimal` sorts by value, and a cell of it opens with the
  number as it is typed. In a percent column, and in a language with a
  decimal comma, a small change could be saved as another number.
- A filter of a table that is in use stays the kind it is when the rows
  change. A text filter could turn into a list that said "All" over an
  empty table.
- The search of a table finds a number and a date as they are shown.
- A question of `s.confirm` or `s.ask` shows on a page whose root is a
  table, a chat, a form or tabs. The handler waited for an answer to
  something nobody saw. A page function that returns the same object each
  time no longer shows one person's question to everyone.
- A handler that waited for a task says nothing to the page the person has
  gone to since. Its `s.reset` emptied the form there, and its
  `ui.FormIssues` stood under that page's fields.
- A draft in a form that was put back with `s.reset` stays when the page
  gets another query.
- `s.task(lambda: work(s))` runs an async `work`, as a handler does. It said
  it was done without having begun.
- A toast from the thread of a plain task shows when it is said, and
  `s.refresh`, `s.navigate` and `s.highlight` work there.
- A tab that is loaded again keeps the host awake while a task runs.
- In a long thread a chat keeps up with the reply. It read every message
  again for each word, which took half a minute for 200 messages.
- What `reply.error` says is always there to read. It was folded away with
  the steps.
- An output of a tool that JSON cannot hold, a picture from a database say,
  no longer keeps the page from being drawn.
- Messages that are loaded into a chat are that session's own copy. An edit
  or feedback changed the app's object, for every session that had it.
- `s.chat(key).load()` keeps as many messages as `max_messages` says, and not
  200.
- What a reply suggested goes when the thread is cleared, when another one
  is loaded and when it is answered again.
- An Enter that ends a word being composed, in Japanese say, sends nothing.
- A numbered list in Markdown goes on counting after a code block, and a
  footnote leads to the note under its own text.
- A step that was under way when a reply was stopped no longer turns.
- A link or a handler that goes from a public page to one that needs a
  sign-in leads to the login page, and from there to that page. It ended
  the session. Signing in on the way to a route of the app's own keeps the
  query and the spelling of its address.
- The login page says why a sign-in was refused only in the app's words. The
  text came from the address, where anyone could write one.
- Two apps under prefixes on one domain each keep their session in a tab.
- Pressing Back twice on a slow connection leaves the history as it was,
  and going back to a page that fails leaves the address of the page that
  stays.
- A dialog in a hidden `ui.Tab` or `ui.AccordionItem` stays closed.
- A `ui.Sidebar(default_open=False)` has a button to open it on a wide
  screen, and Ctrl+B folds a sidebar. It could not be opened there. A cookie
  that nothing read is no longer set.
- `millwork docs --theme` finds a file next to where it is run.
- A press on a page that is being left is not one on the next page. With a
  slow connection the page a person leaves stays on the screen for a
  moment, and a press on its Delete reached the Delete of the page the
  session was on already, another order's.
- What a person did as their connection went away is no longer lost. The
  tab sends it again once it is back. A field went on showing what was
  typed, and Python never heard of it.
- What is typed while the page is asked for again with another query is
  kept, and so is a form that is sent with something else in it. In a
  search box that puts its text in the address, a letter typed while the
  results were on their way was shown and never searched for.
- A draft goes on when the page gets another query. A form that had
  opened with something else by then could not be saved, and said that it
  had changed too often.
- What is typed in a form while it is being saved stays. When the handler
  stored the record the form opens with, it was replaced by that.
- The button of a toast works while the next page is on its way. An Undo
  in a toast of a handler that also goes to another page did nothing.
- A form keeps what is filled in when it is drawn again for something else.
  After a save, a label or a help text that changed emptied it.
- A file that is refused while it is still being sent no longer leaves its
  field stuck with the name of the file.
- A `ui.NumberInput` that is only passed through with Tab says nothing. Its
  `on_change` ran each time, and could put back an older number over one
  that someone else had just stored.
- A `number` field of a form takes a zero after the point. Typing 12.05
  gave 125, and a minus before a zero was lost.
- A `tags` field takes a comma. Typing `red, green` gave the one tag
  `redgreen`.
- A file that `initial` holds comes back when the form is saved. It was
  shown and came back as `None`, and a list of files was refused.
- A form that is saved while a file is on its way waits for the file. It
  went without. When the file is refused the form stays where it is.
- A file that is on its way to a row of a list goes with the row when
  another is removed. It went to the row that took its place.
- A file field takes no second choice while a file is on its way, which
  its label let through and which lost the first. A file that is removed
  meanwhile no longer comes back, and the label of a form that only shows
  opens no picker.
- A choice that was not made in a required `str` field with `choices` is
  asked for. It came through as an empty text.
- A `multiselect` whose choices are numbers can be used. Every choice was
  refused.
- A slider for a field that has no default starts at its lowest value and
  says so. It showed one and was refused as empty.
- A whole number of more than 15 digits, such as an id of 64 bits, is
  shown as it is in a table and in a form, and comes back as it is. The
  last digits were rounded, and two rows whose keys were next to each
  other were taken for one.
- The calendar of a date picker follows the theme's `locale`: its months,
  its days and the day a week starts on. It was in English.
- `cls` works on `ui.Download`, `ui.Tab`, `ui.AccordionItem` and
  `ui.Sidebar`, `separator_after` in the menu of a `ui.FileCard`,
  `searchable=False` on `ui.MultiSelect`, and `description` on a
  `ui.Switch` without a label. They did nothing.
- The tones `muted`, `primary` and `accent` of a `ui.Alert` have a look of
  their own, a dashed line and gray text, a line in the primary color and
  the accent color behind it. They looked like the default.
- The bar of a task that is done is full, wherever the work last put it.
- Texts that were always English are the theme's, such as `running` and
  `waiting` beside a bar without a percentage, `task_failed` in the toast
  of a task that failed, `no_rows` in an empty table, and `notifications`
  for a screen reader.
- The radio buttons, checkboxes, toggles and sliders of a form are called
  by their field's label for a screen reader.
- A file that the browser cannot read is refused with a reason, and the
  next one is sent. A folder dropped on a `ui.FileUpload` left it disabled
  for good, and a file that was deleted or may not be opened did so too, in
  the file field of a form and in a chat, where nothing could be sent any
  more.
- A file that `on_upload` was never told of, because the page was left just
  before, no longer stays in the session and counts against its storage.
  Neither does one that was chosen in a form or a chat and still on its
  way as the page was left.
- A tab that is loaded again while a page is being opened, or while a
  handler goes to another page, has the address of the page it shows. It
  kept the one it came from.
- An empty `.zip` is taken. It was refused as not valid.
- A Word, Excel or PowerPoint file with a password is refused with a reason
  that says so. It was "not a valid .docx".
- A `ui.FileUpload` and the paperclip of a chat are one stop each for the
  keyboard. A hidden field in front of them was another, without a name.
- A row of a `ui.Sortable`, of a `ui.Table` with `on_move` or of a custom
  component with `useRowDrag` stays in the hand when someone else changes
  the list it is dragged in. The drag ended without a word. It still ends
  when the row itself is gone.
- The keyboard no longer jumps to a row of a `ui.Sortable` long after a
  handler turned its move down, when someone else moved it there. It is
  also left alone when the person has gone on to another field before a
  slow handler was done.
- Quick presses of Alt with an arrow on a row of a `ui.Sortable` all count.
  About half of them were lost. A handler can get several of them as one
  move. A key that is held down moves the row on until it comes up.
- With `handle=False` a row of a `ui.Sortable` that is pressed as a whole,
  such as a `ui.Card` with `on_click`, can be dragged. A press that moves
  carries it and opens nothing.
- An option whose value is an empty text, as in `("", "Nobody")`, is shown
  when it is the one chosen. The select of a form said "Choose", and so did
  a `ui.Select` its `placeholder`. In a `ui.ToggleGroup` and in the
  `toggle` widget of a form such an option could not be chosen at all.
- `ui.Textarea(autosize=True)` opens as high as its `rows`, which are 3 when
  nothing is said. It opened at two lines, whatever they were.
- The links in a `ui.SidebarGroup(collapsible=False)` stay inside the
  sidebar's margin. They were 12 pixels too wide.
- A handler that returns what `app.spawn` gave it, as in
  `lambda s, _: app.spawn(work())`, is done at once. It waited for the
  work, and the session took no other press meanwhile. The same goes for
  the connect and the close hook of a page and for a startup hook, where
  work without an end kept the page or the app from opening.
- `justify="around"` and `justify="evenly"` of a `ui.Row` and a `ui.Stack`
  are drawn, and so are `tone="accent"` of a `ui.Text` and `accent` and
  `muted` of a `ui.Stat`. They did nothing.
- `s.focus` waits for a custom component that is still loading. The
  keyboard was put nowhere on the first load of a page. Someone who has
  begun to type or to press by then is left where they are.
- A button with `loading=True` takes no press that was already on its way
  when it began to turn.
- A form that was disabled while its submit was on its way can be sent
  again once it is enabled. Its button stayed grey.
- What is wrong with a custom component is said with the component's name,
  and a mistake in its syntax with the line.
- A custom component can be a `memo` or a `forwardRef`. It was said to have
  no default export.
- The description of a success and of a warning `ui.Alert` has the full
  color of its tone. It was paler than its title, and hard to read.
- A `ui.Slider` in a tab that was closed at first shows its thumb when the
  tab opens. It stayed hidden, from the mouse, the keyboard and a screen
  reader.
- Two forms on a page that have a field of the same name have an id each
  for it. The label of the second form put the keyboard in the first.
- `ui.Field` ties its label, help and error to the control in it. A screen
  reader says them with the control, a press on the label goes to it, and
  one with an `error` has the look of a wrong field in a form.
- `app.reload_theme()` shows all of the new theme in an open tab, its
  locale, currency, strings, logo and favicon too, which waited for the
  page to be loaded again. A tab that connects after the change, or comes
  back to a server that was started again, gets the new theme as well. A
  font from a font service still waits for the page to be loaded again.
- A theme token with a bracket, a quote or a comment that is left open is
  refused. It took every token after it along.
- The menu and the checkbox of a table's row are named after the row, by
  what its first column says, as in "Actions for Ada".
- The footer of a `ui.Card` in a `ui.Sortable` reaches the card's edge
  under the grip.
- The initials of a person without a picture are letters. Someone called
  "Kai (kitchen)" was "K(".
- A form that breaks a limit of its own and a rule of its model says both.
- `TestClient(app.asgi)` in a test with a page of `TestApp` open leaves
  that page open. It ended the page's session, and waited 40 seconds.
- `page.settle` takes a page that is slow to draw as settled once it is
  drawn. It said that something it cannot see was still running.

### Features

- `ui.Checkbox`, `ui.Switch`, `ui.Spinner` and `ui.Separator` take their
  label first, as in `ui.Checkbox("Agree")`. They showed nothing of it. A
  label given twice, first and as `label=`, is an error, and so is a
  component in its place.
- Something put in a component that draws no children, such as
  `ui.Input("Name")`, is a warning. It was left out without a word. A type
  checker refuses it as well.
- A field that is misspelled in a form's `labels`, `overrides` or
  `fields`, or a key in the first two that no field has, is a warning, with
  the name that was likely meant. It changed nothing on the page and said
  nothing.
- A row of a `ui.Sortable` that is held at the side of a board wider than
  the page scrolls it sideways, so a card gets to a column that is out of
  sight.
- Files can be dropped on a `ui.Chat` that takes attachments. They go where
  the paperclip puts them, by the same limits.
- `mw.Reject` and `mw.Thread` can be imported from the package itself.
- Packages updated: lucide-react 1.86, recharts 3.11.3 and Vite 8.4.1 in
  the bundle.

### The manual

- State and handlers says what becomes of a second press while the first
  is at work.
- A new page, What stays the same, says what an app can build on from one
  release to the next, how a change to it is announced, and what may change
  at any time.
- Text says that `ui.Code` shows code without colors. It promised
  highlighting, which there is none of.
- Feedback says which tokens of the theme the colors of a highlight are,
  and Testing how a route is tested next to an open page and how to find
  the question among a page's own dialogs.
- `millwork reference` lists what handlers get, the calls of a chat's turn,
  reply and thread, the session's `id`, `app` and files, and the rest of
  what the package exports. What it lists is what stays the same.

## 0.8.5

### Bug fixes

- A key with a slash in it no longer answers to the part behind the
  slash. With a link keyed `nav/audit` on the page, `s.focus("audit")`,
  `s.highlight("audit")` and `page.find("audit")` in a test went to that
  link, and not to the component keyed `audit`.
- A `ui.Slider` has one thumb. It drew two on top of each other, so it
  took two presses of Tab to pass and a screen reader read two sliders.
  The slider of a `ui.Form` did the same.
- A `ui.Slider` with `value=` goes back when the handler keeps the old
  value. It stayed where it was dragged to, and showed a value the page
  did not hold.

### Features

- Bundle packages updated: lucide-react 1.75, Tailwind 4.3.5, recharts
  3.11 and Vite 8.3.8. lucide gave two icons new names, so
  `circle-exclamation-point` and `triangle-exclamation-point` work beside
  `circle-alert` and `triangle-alert`.

### The manual

- Lists and keys says that a key is any text.
- Inputs says what a control that Python owns shows when the handler
  keeps the old value, and how a handler turns a typed text down.
- Layout says that a text field, a select and a combobox fill their
  width, so each takes a line of its own in a row that wraps, and that
  `cls="w-40"` gives one a width.
- Inputs says that Alt with an arrow moves the last or the first row of
  a `ui.Sortable` into the next list of its group.

## 0.8.4

### Bug fixes

- **A button is as wide as its label.** One on a line of its own, in a
  stack, a card or a grid, was stretched to the full width. `cls="w-full"`
  gives a button that width. A button in the footer of a dialog fills
  the footer on a narrow screen, as before.
- A button is never wider than the place it sits in, and a label too
  long for it wraps. It ran out of its container before, which on a
  phone is off the screen.
- The options of a question in a chat stay inside the question. A long
  one wraps.
- Inline code in Markdown breaks at the edge of its paragraph. A long
  name ran past it before, and off the edge of a phone's screen.
- A custom component is compiled once for a page, however many of it
  the page holds. Every one of them compiled it for itself when they
  were drawn together, so a list of a hundred rows compiled it a hundred
  times. One that is compiled already is drawn at once, where a row
  added to a list showed an empty place first.

### Features

- millwork sends its scripts and its stylesheet gzipped to a browser that
  takes gzip. The first visit to an app fetched about 1.2 MB of them, and
  fetches about 340 KB now, unless a proxy in front compressed them
  already. Each file is compressed once and kept.

### The manual

- The custom component in Custom wraps on a narrow screen.
- Hosting checklist says what millwork compresses.

## 0.8.3

### Bug fixes

- **millwork needs Starlette 1.3.1 or newer.** It allowed versions back
  to 0.47, and those have known vulnerabilities on routes millwork
  serves to anyone. On a Starlette before 0.49.1 a request for a file of
  the bundle with a long `Range` header held the whole process for
  seconds, and every session with it. On Windows, a Starlette before
  1.1.0 could be made to connect to another host with the account the
  app runs as. 1.3.1 is the oldest version with no known vulnerability,
  the ones in how a request's own address is read included. An
  environment that holds Starlette back, with an older FastAPI say, has
  to move it.
- **A form's submit is checked against the form on the page.** The
  server checked a draft against the model alone, so a tab could send a
  value for a field the form hides or leaves out with `fields`, such as
  a row's id, and a choice or a number outside what `overrides` allows.
  A field the form does not show now holds what `initial` held, a row
  of a list keeps the hidden values of the row it was, and a value
  outside a field's `choices`, `min`, `max`, date bounds or `max_length`
  is an issue on the field, unless the field held it when the form
  opened. A draft is checked against the `initial` it was made from,
  also when the page has drawn the form with another since. A key the
  form has no field for no longer reaches the model, so a model with
  `extra="forbid"` does not report it. A test that
  submits a draft gets the same check, with its rows taken as the rows
  the form opened with, in their order. A test that removes or moves
  rows says which row each one was, with `"@row"`.
- **A chat's reply draws only the app's own pictures.** A picture is
  fetched the moment it is drawn, so a model that read a document from
  someone else could be made to send what it read to their site, as the
  address of a picture at the end of its answer, with no click. A
  picture from another site is now a link in a reply. `ui.Chat(...,
  images="all")` draws every picture as before.
- **An app that browsers reach directly answers only to names it
  knows.** Another site's page could give a name of its own the address
  of the machine an app runs on, localhost included, and then read the
  app and press its buttons in the visitor's browser, where the app has
  no sign-in. An app that is not proxied now answers 421 to such a name.
  It answers to an address, to `localhost`, to a name without a dot, to
  a name under `.local`, `.lan`, `.home`, `.corp`, `.internal`,
  `.home.arpa` or `.test`, and to its machine's own name. An app reached
  by another name without a proxy, through a tunnel say, names it in the
  new `App(hosts=[...])`, where `*.example.com` stands for every name
  under one. A proxied app is not checked, since its proxy decides which
  names reach it.
- **The default `files` folder is checked before it is swept, and a
  folder that is another user's stops the app as it starts.** Where
  another local user had put a link in its place before the app first
  started, the sweep at startup removed directories of the app's own
  user. The sweep now removes only directories named for a session.
- A chat takes a message's command only when it is one of its
  `commands`, and a question asked with `dismissable=False` is not
  answered by a `cancel` sent to its dialog.
- Parsing what one client sends, and checking its forms, is held to
  about a tenth of the server's time. One socket that sent large nested
  messages without a pause held every session of the app for as long as
  it sent, and made the process take a gigabyte. Such a client is now
  read more slowly, and nobody else waits.
- A socket has ten seconds to say hello, in a message no longer than a
  hello is, and 64 from one address may be waiting to. A socket that
  said nothing was kept for as long as it liked, outside every cap.
- Only an event in an open question passes the bound on events in
  flight, with a bound of its own. Any event on a node with `/@ask:` in
  its name passed it.
- A tab that sends requests and does not read the replies is read no
  further until it has. The replies were kept without a bound.
- A file's declared type is kept only as a plain `type/subtype`, on the
  server and in the tab. A type such as `application/pdf;,text/html`
  passed as a PDF and was opened by the browser as a page, in a
  `ui.Pdf` or from a `ui.FileCard`.
- **The name of an event or a request is 64 characters at most, on one
  line**, and a sign-in name goes into the log on one line. A visitor
  could write lines of their own into the server's log and fill it a
  megabyte at a time. A custom component whose `events` has a longer
  name says so when it is made. A sign-in name over 256 characters or a
  password over 1024 is refused.
- `auth.check_password(password, None)` says no after the same work as
  for a wrong password. The check in the manual's example skipped the
  work for a name nobody has, so its timing told a visitor which names
  are users. An app that copied it calls
  `auth.check_password(password, USERS.get(username))` to close that.
- `auth.Dev` is allowed by `--debug`, as the manual says. It was decided
  when the app was made, before the flag is read, so an app with `Dev`
  needed `debug=True` in its source, and carried debug mode and that
  sign-in wherever it was deployed. It is decided when the app starts.
- An app in debug mode says so in the log the first time it serves a
  visitor from another address, or through a tunnel or a proxy on the
  same machine, since such a visitor reads the text of exceptions and
  is the `Dev` user where the app has one.
- Every answer carries the headers against sniffing, framing and
  referrer leaks. The answer to a route that raised went out without
  them.
- Starting an app leaves the files of sessions that are open in another
  app of the same user. With the default `files` folder, which they
  share, it removed what such a session had held for over an hour.
- The manual's search looks at 200 characters and 12 words of a
  question, and remembers the forms of a bounded number of words. On a
  manual served with `millwork docs` a visitor could hold the server
  for seconds with one long question in "Ask the manual", and make its
  memory grow with every word nobody had asked before.
- `millwork shot` says so when it runs the browser without its sandbox
  because it is run as root.
- The sign-in route takes a body of 16 kB at most, which is room for a
  name and a password, and closes the connection on a longer one. It
  read a body of any size into memory before it knew who was asking.
- The session cap per client counts an IPv6 address as its /64 network,
  as the count of wrong passwords does. Each address was a client of its
  own, so one machine with a network of them could open sessions up to
  the cap of the process, and end the sessions that were waiting for
  their tab to come back.
- Wrong passwords from IPv4 visitors are counted by each one's address
  when the server's socket takes both kinds of address. Their addresses
  arrive written as IPv6 ones there, and all of them counted as one
  place, so thirty wrong passwords a minute from anyone turned every
  IPv4 visitor's sign-in away.
- The source of a custom component is asked for by name, and a name no
  file can have, one that is too long say, is answered with 404. It was
  a 500 with a traceback in the log.

### Features

- `ui.Markdown` and `ui.Chat` take `images`, which says which pictures
  in the text are drawn: `"all"`, `"own"` for the ones under the app's
  origin, or `"none"`. A picture that is not drawn is a link to it.

### The manual

- App options says what a client is for the session cap, and Providers
  that an IPv6 address counts as its network.
- Chat and Text say which pictures a reply and a Markdown text draw.
- Form says what a submit is checked against on the server.
- Deployment says what one visitor's messages may cost the server.
- Providers shows a password check that takes as long for a name nobody
  has.
- Custom says that a component's file is served to anyone, signed in or
  not.
- App options and Development say which names an app answers to.
- Testing says how a submitted draft is checked.

## 0.8.2

### Bug fixes

- **A task shows the words of `mw.Failed` to the person, and of no other
  exception.** A task that failed showed the words of whatever it raised,
  under the bar, at the steps and in the toast, and they can name a
  table, a host or a path. Outside debug mode the page now says
  "Something went wrong." in their place, as a chat does for a reply
  that raised. The log has the words, and so has `task.error` for the
  app. A task that raised `ValueError("the file is empty")` to tell the
  person so raises `mw.Failed` for it.
- Work that raised a `TimeoutError` of its own, from a wait or a socket
  inside it, ended its task as one that ran past its `timeout=`, with
  "exceeded None s" when it had none. The task fails with what the work
  raised.
- `s.reset(key)` went to the tab before the drawing that came with it. A
  handler that changed the state behind a `default=` and then called
  `s.reset` put the component back to the default it had before, so a
  "Clear" button left the typed text in the box. The reset now follows
  the drawing, as `s.focus` does.
- A long list whose rows left one end while others came on at the other
  was sent whole: the last five hundred lines of a log went to the tab
  again at every new line. Such a list now sends the rows that came, and
  any row between that changed, as long as that is at most half of it.
- `ui.Progress(task=...)` of a task that failed showed the last message
  the work had set under the bar, and the reason only when there was no
  such message. A task that said "Reading" and then raised
  `mw.Failed("the file is not UTF-8")` showed "Reading". The bar shows
  the reason, as `ui.Steps` does.
- A handler that only fired a signal was warned that it changed nothing
  the page shows. Firing a signal counts as something done.
- `ui.Link` and `ui.Button(href=...)` refused a `#heading` by itself,
  which a link in `ui.Markdown` takes. They take it, and it scrolls to
  that heading of the page the link is on.
- `ui.Download(content=...)` given a callable that wants arguments failed
  at the click. It fails when the page is built, and the message says
  that the callable reads the session with `mw.session()`.

### The manual

- Tasks says which words of a failed task the person sees.
- Files says that the callable of a `ui.Download` takes no arguments.
- Charts says that the slots of `colors` run from 1 to 5.
- Data says what a table of the last lines of a log sends.
- Navigation says what a `#heading` by itself is.
- Pages and routes says how one function is the page of two paths.

## 0.8.1

### Bug fixes

- Files past `max_files` were left out without a word. Three files
  dropped on a `ui.FileUpload` that takes two uploaded two, and nobody
  was told of the third, the person or the app. So it went with a second
  file dropped on a zone that takes one, with a file field of a form,
  and with the attachments of a chat. The place now names the files it
  did not take, and `on_reject` of a `ui.FileUpload` gets each of them,
  with the new `file_too_many` or `file_too_many_one` of the theme's
  strings as the reason.
- The composer of a chat counted `max_files` for each choice of files
  and not for the message. Files attached in two goes could be more than
  a message takes, and the ones past it were shown as attached and then
  not sent. It counts the files the message already holds.
- A row that the page took away while one of its cells was open for
  typing left the keyboard on no part of the page. The keyboard is on
  the cell that took its place, as it is when the row goes while the
  keyboard is on a closed cell.
- Work in a thread that raised could lose what it had reported just
  before: the last progress, the message under the bar and the step it
  failed in. The task ended as failed with none of them, now and then
  and most of all on a machine with one core. They are kept.

### Features

- `mw.Failed("why")`, raised by the work of a task, ends the task as
  failed with that message. It is for a failure the app expects, such as
  a file that is not what it should be. The log has one line for it and
  no traceback, also when the task has only an `on_done` or nobody
  watching it. Any other exception is logged as before.

### The manual

- Files says what happens to files past `max_files`, and that a session
  holds 200 MB of files unless `mw.Files(max_session_mb=...)` says
  otherwise.
- Tasks says that `ui.Progress(task=..., label="")` shows the bar without
  the task's label.

## 0.8.0

### Bug fixes

- The `emit` a custom component gets was another function at every
  drawing. A component that handed it to rows wrapped in React's `memo`,
  as the manual says to for a large one, drew every row again at every
  change. It is the same function from drawing to drawing.
- In a test, `page.settle` called from work that the session itself
  runs, such as a `page.click` handed to `s.spawn`, counted that work
  among what it waited for. It was let go only while it saw a question
  open, and gave up after ten seconds when the question was answered
  before it looked. It no longer waits for the work it is part of.

### Features

- A custom component can import `useRowDrag`, `RowGrip` and `Editable`
  from `millwork`. `useRowDrag` lets the rows of a list or a table of
  the component's own be dragged into another order by a grip, or moved
  a place at a time with Alt and an arrow key. `Editable` is a text
  that becomes a field when it is pressed, said on Enter or on leaving
  the field and left alone on Escape. Both show what was done at once,
  and set it back when the page did not take it.
- `ui.Column(group=...)` puts one heading over the columns of a table
  that stand next to each other and name the same group, such as a
  year over its quarters. An outline names such a column by its group
  and its header.
- `ui.Table(on_move=...)` gives each row a grip to drag it into another
  order by, or to move it a place at a time with Alt and an arrow key.
  The handler gets a `ui.RowMove` with the row's key and its new place,
  and a row the handler leaves where it was goes back. Such a table is
  not sorted, filtered, searched or paged, and has at most two hundred
  rows. In a test `page.move_row(table, key, to)` drags one.
- `ui.Column(editable=True)` and `ui.Table(on_edit=...)` let the cells
  of a table be typed over where they stand: a text, a number, a
  percent typed as it is shown, and a yes or no. The handler gets a
  `ui.CellEdit` with the row's key, the column and the value in the
  column's type, and a cell the handler leaves as it was goes back.
  The arrow keys go between such cells, Enter, F2 or typing opens one,
  and Enter and Tab say the value and go on. It does not go with rows
  that are pressed, and without `on_edit` the columns are shown as any
  other. In a test `page.edit(table, key, column, value)`
  types over one.
- `emit` in a custom component gives a promise that is over when the
  session is done with the event and the page is drawn, whether a
  handler took it or not. In a test such an event leaves a `heard`
  command in `page.commands`.

### The manual

- Custom components has a section on rows that are dragged and text
  that is typed over, with a list to try.

## 0.7.0

### Bug fixes

- A reply that was still being written was lost to a tab that was
  loaded again, and to a chat that left the page and came back: the tab
  showed "Thinking" until the reply was over, and only then the whole of
  it. The tab now keeps a reply on its way wherever its chat is, and a
  tab that is loaded again, or that fell too far behind to be caught
  up, is told the reply as far as it has come.
- A reply was shown twice for as long as its handler went on after it,
  saving the thread say. It is shown once.
- A `ui.Floating` that is `draggable` took the press on a menu item, on
  an option of a select and on a button in a dialog that it declares,
  so none of them did anything, and a drag inside such a dialog moved
  the floating thing under it. What is drawn outside the floating thing
  has its presses to itself, also at the edges of one that is
  `resizable` and of the window of a `ui.Assistant`.
- A floating thing was not moved by a drag that began inside a
  selection of text, which the browser took for a drag of the text.
  The button and the window of a `ui.Assistant` are dragged the same
  way and have the same fix.
- A floating thing, and the window of a `ui.Assistant`, that was let
  go right after the last move of a drag or a resize ended one move
  short of where the pointer was. Where it ended was read off the page,
  which had not drawn that move yet. It ends where the pointer lets go.
- `millwork shot` waited without end for a browser that had started
  and then stopped answering. It now gives up after a minute and says
  what the browser did not answer. A browser that starts and then
  says nothing, which happens now and then, is started again, up to
  three times.

### Features

- `await reply.ask(question, description, options=...)` asks the person
  a question inside a chat's reply and waits for the answer. The
  options are buttons, the call returns the value of the one pressed,
  and the question then shows what was chosen. `primary` names the
  option that stands out and `timeout` ends the wait with `None`. A
  reply that is stopped ends its question as not answered. The question
  is a part of the message, `data-ask`, so a thread that is saved and
  loaded shows it as it ended, and the time it waited is left out of
  how long the reply took. In a test `page.send` returns with the
  question open, `page.outline(as_text=True)` has it, and
  `page.answer("yes")` answers it. `reply.data` no longer takes the
  kind `ask`, which is this part's.
- `ui.DragHandle` is the part a `ui.Floating` is dragged by. With one
  inside, such as the row along its top, the floating thing is dragged
  by that part alone, and the text in the rest of it can be selected.
  Without one it is dragged by the whole of it, as before.

### The manual

- Chat has a section on a question in a reply, with a check before a
  tool runs, a tool that lets the model ask, and a tool that runs in a
  thread. Testing says how a test answers one.
- Layout shows a floating panel that is dragged by a handle.

## 0.6.7

### Bug fixes

- Escape over the open list of a `ui.MultiSelect`, or of a form's
  `multiselect`, also closed the dialog or the sheet the field was in,
  and what was filled in there was gone. The key now closes the list and
  goes no further. With the list closed it closes the dialog, as before.
- A chip of a multiselect was as wide as its label, so a long one ran
  out of the box and took its cross along, and it could not be taken
  out again. A chip is now cut to the box with its cross kept, and shows
  its whole label under the pointer.
- In a `ui.Form` with `layout="horizontal"` each label was as wide as its
  own text, so the fields started at different places, and a field's
  help and what was wrong with it stood beside the field and squeezed
  it. The labels now share a column as wide as the widest of them, a
  long label wraps, and the help and the issue stand under the field. A
  switch and a checkbox stand in the column of the fields. Where the
  form has little room, on a phone or in a narrow dialog or card, the
  label goes above its field.
- A connect hook that sent the session on with `s.navigate` had its own
  page built and drawn first, and left that page in the browser's
  history, where the back button led to it and was sent on again. The
  page is no longer drawn, and where the session lands takes its place
  in the history. When that page's connect fails, or it is a route of
  the app and no page, the page that sent the session on is drawn after
  all. Pages that send the session on to one another without end are
  stopped after twenty, with an error in the log.
- A handler that set state and then waited on a task that was started
  earlier, in a connect hook for one, did not show what it had set until
  the task was done. The page is now drawn as the wait begins, as it was
  for a task the handler had just started.
- The chosen option of a `ui.Select`, or of a form's `select`, that was
  too long for its box was cut off mid letter. It now ends in three
  dots.
- In a table of more than 200 rows the column of checkboxes was wider
  than in a shorter one.
- The cross of a `ui.Dialog` or a `ui.Sheet` lay over what was under it.
  A long title ran under the cross, and without a title the cross sat on
  the first thing in the dialog, right beside the cross of a field that
  can be cleared. A title now stops short of the cross, and a dialog or
  a sheet without a title begins under it.
- In debug mode, a task in a thread was said to have changed the session
  state when a page's `connect` or `close` hook had, on a change of page
  while the task ran. The same went for a chat's reply or an async task
  that began in that time, and for a handler that went on after waiting
  for another task or for a question. The warning now holds back for all
  of these. Code that was running already and writes after a wait of its
  own, on `asyncio.sleep` or on a model's answer, is still taken for the
  thread.

### Features

- `ui.Table(fill=True)` gives a table the room that is left on a page
  that fills the window, in place of a `height` worked out by hand. Its
  rows scroll inside it. It works on a child of the page, in a
  `ui.Stack` that fills and in a pane of a `ui.Split`.
- A `tooltip` on a `ui.Card`, a `ui.Field` and a field of a `ui.Form`
  is an explanation behind a mark beside the title or the label, shown
  when the mark is pointed at or has the keyboard. A form takes it from
  `labels`, `overrides` or the model's `json_schema_extra`. The theme's
  new `tooltip_mark` says what the mark is: `help`, a question mark and
  the default, `info`, or `underline`, a dotted line under the text. An
  icon is a stop for Tab, answers to a tap, and has the explanation as
  its name for a screen reader. In a test, `page.text()` holds the
  tooltips.
- In a test, `page.issues()` is what a form was told is wrong with the
  draft it was last sent, as `(pointer, message)` pairs, and
  `page.cancel(form)` presses a form's cancel button.
- The button of a `ui.Form` turns while a submit takes more than a
  moment, as a `ui.Button` with `loading` does, so a save that takes a
  second no longer looks like a press that did nothing. It needs nothing
  from the handler. A submit that is answered at once shows nothing.
- `ui.Column(lines=1)` cuts a cell to that many lines, with three dots
  where it ends. The whole text shows under the pointer and the table's
  search reads all of it. A column with `lines` and no `width` takes the
  width the other columns leave, two such columns share it, and the
  columns beside them keep the width they asked for.

### The manual

- Tasks says that a page is drawn while its handler waits on a task, and
  that `key=` with `replace=True` lets the last of two presses win.
- Sessions has `s.navigate` from a connect hook, for an address that
  leads to another.
- Layout says that a `ui.Split` drawn where another stood keeps its
  widths until it has a `key` of its own.
- Theming has a test that names the strings a release added, which show
  in English until the theme has them.

## 0.6.6

### Bug fixes

- The query of an address was lost on most ways into a page. A page
  opened at `/tickets?view=open` by its address, by a reload or by the
  forward button got `/tickets` as its `s.path`, and only a link inside
  the session kept the query. A reload after such a link started a new
  session, so the state went with it, and a link from there to the same
  page without a query left the old one in the address bar. The
  query is now part of where a tab is on every way in. It also comes
  back after a sign-in, when the login page returns the visitor to the
  page they asked for.
- `ui.Card(padding=False)` kept sixteen pixels of its own above and below
  what it holds, so a list, a table or a `ui.Chat` in it had an empty
  band at the top and the bottom. The content now reaches all four
  edges, and a title keeps the room above it. A card that wants the band
  back says `cls="py-4"`.
- In a test, `page.action` on a `ui.Chat` sent what a table's row action
  sends, which the chat dropped without a word, so the test passed and
  had checked nothing. `page.action(chat, id, message)` now presses the
  action under that answer. A chat event that names no message of the
  chat, an action the chat does not have, feedback that is not `"up"`,
  `"down"` or `None`, and a regenerate or an edit that is switched off
  now fail the test with a `LookupError`, as any other event the page
  does not take.
- The not-found page's `s.params["path"]` is the path without its query
  on every way in. After a navigation inside the session it used to hold
  the query as well.
- A `ui.Link`, a button with `href`, a link in `ui.Markdown` or
  `s.navigate` to a path that `app.route` or `app.mount` serves landed
  on "Page not found", since the session took every path of the app for
  a page. The browser now asks for such a path itself, as it does when
  the address is typed. What a route sends as an attachment is saved and
  the page stays where it is. In a test the session stays on its page
  and the command `load` carries the path.
- An address with a tab or a line break in it, such as `"/\t/host"`,
  passed the tab's check for a path of the app, and a browser reads it as
  `//host`, which is another site. An `href` built from text a visitor
  wrote could lead off the app that way, on a middle click, in a new tab
  or on the login page. Such an address is now refused, as one with a
  backslash already was.
- A path a tab names is at most 16 kB with its query, and a page asked
  for at a longer address answers 414. The way back through a sign-in
  keeps at most 2000 characters and leaves a longer query behind, since
  it rides in a cookie that a browser drops when it grows too large.
- `ui.Download(content=...)` with an async function failed with "cannot
  download a coroutine". The function is now awaited. `s.download` with
  one says that a handler awaits it first.
- `ui.Column(width="20rem")` was accepted and not applied, since only a
  number was. A width as text is now a CSS length.
- In a test, `page.text()` held the word "end" while a question from
  `s.confirm` stood on the page.
- A row of a table that can be pressed, through `on_row_click` or
  `selection="row"`, could not be reached from the keyboard. Tab now
  stops at one row of such a table, the arrow keys, Home and End move
  between the rows of the page, and Enter or Space presses the row.
- A chart with `on_click` took no press from the keyboard. Enter or
  Space now presses the point the tooltip is on, which the arrow keys
  move. Tab stops at a pie chart once, where it stopped twice.

### Features

- `s.query` is what follows the `?` of the address. `s.query.get("view",
  "open")` gives one value and `s.query.getlist("tag")` every value of a
  name that comes more than once.
- An icon takes the name lucide gives it today as well as the older one
  the bundle carries it under. `circle-check`, `triangle-alert`,
  `chart-column`, `house` and sixteen more now work, in an `icon` prop
  and in the import of a custom component. `mw.ICONS` still lists the 150
  icons by the names they are carried under.

### The manual

- Path parameters has a section on the query.
- Testing shows how a test presses what stands under a chat message, an
  action of the app's own, feedback, regenerate and edit.
- Layout says what `padding=False` does to a card.
- Text and Custom components say that lucide's current names work.
- Navigation and Routes and middleware say what a link to a route does.
- Data says what a column's `width` takes and that a table short of room
  gives a column less.
- Testing says where the text of `s.confirm` stands in the dialog, and
  what a click on a link to a route does in a test.
- Data and Charts say how a row and a chart are pressed from the
  keyboard.
- Testing says that a row action with `confirm` waits for
  `page.answer`, and that a notice is read as `page.notices[-1].tone`.
- Custom components says that a component mounts a little after the
  page shows.

## 0.6.5

### Bug fixes

- `ui.Form` over a model that holds itself, such as a folder with a list
  of folders, ended in a `RecursionError` and thousands of lines of
  traceback. It is now refused in one line that names the model and the
  field where it comes back. A form is drawn whole, so each level gets a
  model of its own, or the field is left out with
  `json_schema_extra={"hidden": True}`.
- A row of a union in a form lost everything when it was given another
  type, also what both types have, such as a name, and a hidden id, so an
  edit form no longer knew which row it was. The row now keeps the fields
  both types show in the same way and the ones both hold hidden. The rest
  gets the new type's defaults, as before.
- `labels` did not reach the heading of a nested model in a form, which
  kept the model's own title. The heading is the field's label now, as it
  is for every other field.
- `page.text()` in a test held the key of a form and none of what stands
  at its fields. The key is out, and the labels, help, placeholders and
  choices of the fields are in.

### Features

- In a `ui.Header` the link of the page the tab is on, the one marked
  `active=True`, has a line under it. Its heavier weight alone did not
  tell it from the others.
- In a form laid out in columns, a list of rows and a union lie across
  all the columns, and the fields of a row stand in the same columns.
  Before, a list sat in one column with its rows cramped into it.

### The manual

- Sessions said a session's tasks are canceled before a page's close
  hook runs. That holds when the session ends. A move to another page
  leaves them running, which the page now says.
- Tasks has a section on a task that listens: `quiet=True`, and a page
  that cancels its own task in its `close` hook.
- Form has a section on models in a model: nested models, lists of rows,
  unions and where their labels come from, `item_label`, hidden fields
  and a model that holds itself. `millwork reference` names the three
  widgets that come from a field's type.
- Testing says how an app sets up pytest-asyncio, that a node's
  `children` are ids, that `page.text()` takes in what is not shown at
  the moment, what a notice holds, and that a chart's data names its x
  column `x`.

## 0.6.4

### Bug fixes

- A color a theme set under `tokens.light` alone also painted the dark
  scheme, where a light background then stood under the dark scheme's
  light text. A color under `light` is now for the light scheme only, and
  the dark scheme keeps its default until `dark` names the token, as the
  manual says. `radius` and the fonts hold in both, as before. An app
  that relied on a brand color under `light` to reach the dark scheme
  now names it under `dark` as well.
- A strip of `ui.Tabs` wider than its place was cut off, on a phone
  above all, with the last tabs out of reach. The strip now scrolls
  sideways and brings the chosen tab into sight.
- `app.reload_theme()` did nothing for an app whose `public/theme.json`
  was not there when it started. A theme file written while the app runs
  is now read. In debug mode such a file is picked up when it is saved.

### The manual

- Theming has a section on changing the theme while the app runs, with
  `app.reload_theme()`, which is now in `millwork reference` too.
- `mw.Step`, the item `ui.Steps(items=)` takes, is in `millwork
  reference`.

## 0.6.3

### Features

- `ui.ColorPicker` picks a color. Its button shows the color with its
  hex code and opens a square for saturation and brightness, a strip for
  the hue and a field for the code. `swatches` are colors of the app's
  own, each picked with one press, `clearable=True` gives a way back to
  no color, and `compact=True` shows the color without its code. The
  value is a hex code such as `#3b82f6`. A color that is dragged shows at
  once and reaches `on_change` when it is let go. In a form, a text field
  with the `color` widget is a color picker, and takes `swatches` too.

## 0.6.2

### Features

- A table with `selection="rows"` selects a run of rows at once. With
  shift held, a press on a row's checkbox sets every row from the last
  checkbox used to this one to the same state, selected or cleared, in
  the order the table shows them. Shift with Space does the same from
  the keyboard. A run covers only rows on the page in view, and
  `on_select` receives the keys as before.

## 0.6.1

### Bug fixes

- A page with a `ui.Sortable`, a `ui.MultiSelect` with `sortable=True`
  or a `ui.FileUpload` low on it gave the window a second scrollbar, as
  long as the page and with nothing to show. Each has an element in it
  that is hidden where it stands, what is said to a screen reader and
  the browser's own file field, and that element reached out of the part
  of the page that scrolls. The body of a page now holds whatever is
  placed in it, and the three keep theirs to themselves.

## 0.6.0

### Bug fixes

- A toast with an action stayed on the page after its button was
  pressed, and a second press did nothing. The action runs once, so the
  toast now goes with the press.

- `page.text()` in a test gave the name of an icon, a size such as
  `72rem`, where a link goes and what is in `cls` among the text of a
  page, so `"plus" in page.text()` held for a page with a plus icon and
  no such word. They are left out.

### Features

- `ui.Sortable` is a list whose rows a person drags into another order,
  by a grip down the left edge of each row or by the row itself, with
  the mouse, a finger or the keyboard. Lists with the same `group` take rows from
  each other. `on_move` gets a `ui.Move` with the row's key, the list it
  came from, the list it was dropped in and its place there, and the
  page it draws is where the row ends up. A list can be in a row of
  another list. In a test, `page.move(row, to, into=)` moves a row.

- `python -m millwork` is the `millwork` command, for a script that
  starts a server with `sys.executable`.

### The manual

- Custom components says what `children` is, an array with one element
  for each child, and shows a component that wraps each.

## 0.5.4

### Bug fixes

- A `ui.Select` whose value the page holds told the page its value was
  `None` when a handler gave it new options and a value among them, once
  a person had opened it. `on_change(None)` ran right after the handler
  and undid what it had set, and the select went blank. The select
  dropped a value that was not among its new options, going by the value
  it had before. It now leaves a value the page holds to the page. A
  select that keeps its own value still drops one that is gone and says
  so.

- `s.clipboard` said "Copied" whether or not the text was copied. On a
  page that is not served over HTTPS or from localhost a browser has no
  clipboard, and a browser may refuse the write. The person is now told
  that copying failed, in the new theme string `copy_failed`.

- `millwork shot` of a page with a `ui.Chat` waited out its whole
  `--timeout` and said the page was still changing. The fade at the edge
  of the chat's messages is an animation that goes by the scroll and not
  by the clock, and it was taken for a page at work.

- A highlight was drawn over everything, the window of a floating
  assistant included, where the window covered part of the highlighted
  component. A frame now lies just over the layer its component is in,
  so a window or a dialog over the component is over its frame too.

- A `ui.Assistant` was under an open dialog or sheet, dimmed and
  blurred with the page, and could not be used. Its button and window
  now stay on top of one, under a toast. A press or typing there does
  not close the dialog, Escape there is for what it was pressed in, and
  a screen reader still reads it. A menu, a select's list, a popover
  and a tooltip lie over the window, so one opened in it shows. A
  question from `s.confirm`, `s.ask` or a button's `confirm`, and a
  dialog or sheet with `dismissable=False`, lie over the assistant,
  which waits under them with the rest of the page. The window can
  cover part of a dialog and the button a corner of a sheet, until they
  are dragged aside or minimized.

### Features

- A chat says that a reply is on its way while nothing of it shows yet,
  with a spinner and the word "Thinking". Before, the Stop button was the
  only sign until the handler said something. It is gone once the reply
  has ended. `reply.status(text)` takes the word's place, and
  `ui.Chat(waiting="dots")` shows three dots in a bubble instead.

- The button of a minimized `ui.Assistant` shows a spinner while a chat
  in its window is making a reply, and a dot when a reply came while it
  was minimized. A screen reader hears the new theme string `new_reply`.

### The manual

- Inputs has `s.clipboard`, for a Copy button, and Testing says how a
  test reads what was copied. Development says why a full-page picture
  from a tool of your own shows one window's height.

## 0.5.3

### Bug fixes

- What was typed in a row of a repeatable list in a form was not what
  the form submitted. The tab kept a row's fields at the wrong place in
  the document, `/ranges/0/ranges/label` for `/ranges/0/label`, so the
  row arrived empty, the model refused it, and the refusal was shown at
  no field. Every form with a list of models or of a union was hit. An
  app that worked around it by overriding a row field's `pointer` takes
  that override out. `labels` and `overrides` now reach a field in a row
  that is one of several models, and a file field there takes its upload.

- An issue for a place with no field of its own was shown nowhere, so a
  refused submit looked like a button that did nothing. That is one tag
  of a list of tags, a field the form leaves out, or a pointer the app
  spelled wrong in `ui.FormIssues`. It is now shown at the nearest field
  above it, and at the foot of the form when there is none.

- The button under a repeatable list said "Add" in English whatever the
  theme said. It now comes from the theme's string `add_item`, which is
  `Add {item}`. A form select's "Choose" placeholder, a `ui.FileUpload`
  button's "Choose file" (the new string `choose_file`) and the label of
  a `ui.Assistant` follow the theme too.

- A function in a table's `tones` that returned something that is no
  tone, as one written `(value, row)` for `(row, value)` does, was taken
  without a word and drew a cell with no tone. It is now a `ValueError`
  that names the column.

- `millwork run --reload` without `watchfiles` looked at every Python
  file under the folder, those of the project's virtual environment
  included. The first pass after each start only notes when a file was
  last changed, so where a pass takes long an edit made during it was
  never seen, and a later one was seen a pass late. It now looks at the
  app's own files and passes over a virtual environment, a hidden
  folder, `node_modules` and `site-packages`. An app given as a file
  outside the current folder has its own folder watched as well.

- A toast made while a dialog, a sheet or a question was open showed
  behind the dimmed page, blurred, and its action could not be pressed.
  Behind a sheet at the side it could not be seen at all. A toast now
  shows on top.

### Features

- A handler that keeps its turn for over 250 ms is warned about, once
  per session and handler, as a slow page function is. Nothing is drawn
  for its session in that time, and a handler that does not `await`
  keeps every other session waiting as well. The time it waits on a
  task, a question or another page does not count.

### The manual

- Forms says which of a row field's two pointers goes where, that a
  long `max_length` makes a multi-line box and how to keep one line.
  Tasks says which waits of a handler draw the page meanwhile, a task,
  a question and another page, and how to wait for several tasks.

## 0.5.2

### Bug fixes

- An upload of a text file such as a `.csv` was refused as "not UTF-8
  text" when its first 64 bytes held a character in another encoding,
  which is how a spreadsheet on Windows saves one. Text is now taken in
  any encoding, and a file is refused only when those bytes hold a NUL
  and are not UTF-16 or UTF-32. The app gets the bytes as they were
  sent and decodes them. The theme string `file_not_text` reads "the
  file is not text".

- A session file that a browser can run script in, such as HTML, XML
  or an SVG, could become a page of the app in the tab. A file in a
  chat message opened in a new tab, `ui.Pdf` framed whatever `FileRef`
  it was given, and an SVG picture could be opened in a tab by hand.
  The page's Content Security Policy kept a script in such a file from
  running, so an app that had dropped or loosened the policy had
  nothing else in the way. The tab now gives a session file its type
  only when a browser runs nothing in it. A chat attachment of any
  other type is saved, as `ui.FileCard` saved it already, and `ui.Pdf`
  leaves its frame empty for a file that is no PDF. An SVG is still a
  picture on the page, and opened by hand it is a page that reaches
  nothing of the app. The address a custom component gets from
  `fileUrl` is plain bytes for a file of any other type. Markdown now
  opens in a tab as text, from `ui.FileCard` too.

### Features

- `millwork shot app.py /orders` saves a picture of a page as a browser
  shows it. It serves the app on a free port and drives a Chrome,
  Chromium, Edge or Brave that is already on the machine, so nothing is
  installed for it. `--full` takes the whole page, `--width` and
  `--height` set the window, `--dark` is the page as a browser set to
  dark shows it, and `--user` signs in as a user in an app with
  sign-in. A browser that will not start is passed over for the next
  one found, and `--no-sandbox` is for a container that allows a
  browser no sandbox. The picture is of the page as it opens.

### The manual

- Files says what an upload is checked for, and that a text file's
  encoding is the app's to know. Development describes `millwork shot`.

## 0.5.1

### Bug fixes

- A session whose tab had gone kept drawing its page for the whole
  `session_grace`, at every fire of a signal it follows and every report
  of a task, and the tab that came back was sent each of those patches.
  What they change is now left undrawn while no tab is on the session,
  and the tab that comes back gets one drawing of it. `s.outline()` is
  the page as the tab last had it until then.

### Features

- A dialog the person has to answer. `ui.Dialog(dismissable=False)` has
  no cross, and Escape and a click outside do nothing, so it closes only
  by what the page puts in it. `ui.Sheet` takes the same option, and so
  does `s.confirm`, which then leaves its two buttons as the only way
  out. One given to `s.ask` stays until it is answered. The session
  refuses a `close` from one, and a `cancel` from a form that shows no
  Cancel.

### The manual

- Sessions says what a session does while its tab is away. Testing says
  that a recent Starlette's `TestClient` wants `httpx2`. Feedback shows a
  dialog that cannot be dismissed.

## 0.5.0

### Bug fixes

- The warning for a slow page function said to move I/O out of it, also
  to a page that does none and is slow for its size alone. It now names
  that case too, and says to show fewer rows at a time or to have the
  tabs that are not open in `ui.lazy`.

- The warning for a handler that changed nothing was said of handlers
  that had done their work. An `on_change` that keeps a draft the page
  does not draw was one, and so was the change to an empty value that a
  field with `clear_on_submit` sends after its Enter, when `on_submit`
  had emptied the draft already. A table's `on_select` that keeps the
  ticked rows for a button to use was another, and so was a custom
  component that reports something once, such as the browser's time
  zone. The warning is now for a press, which is a click, a submit, a
  row or card action, a click on a table's row and a choice from a menu.

- The limits of a form's file field were only held in the browser when
  they were set with `overrides`, as `{"/receipt": {"accept": [".png"],
  "max_size_mb": 2}}`. The server took any file up to the app's own
  limit. It now goes by the form as it was drawn, so those limits hold,
  and a file field that `fields` leaves out takes no upload.
- A row with bytes that are no text in it, a blob from a database say,
  failed the whole page with a `UnicodeDecodeError` in a table and in a
  chart, and so did a `memoryview`, which is what some database drivers
  give for one. Such a cell now shows how many bytes it holds, as
  `4 bytes`.
- `reply.error(text)` in a chat was shown and not kept, so a failed
  answer was an empty one after a reload. It is kept with the message
  now. A text part of a stored message was left marked as still
  streaming, and is marked done.
- A password check that raised gave an error page of the server's.
  The sign-in page now says that sign-in is not working right now, and
  the exception is in the log.
- Nothing slowed down someone guessing passwords. Wrong passwords are
  now counted for a minute, and after five for one name from one
  address, or thirty from one address, the next try is turned away
  without a check. An app behind a proxy needs `proxied=True` for this,
  or every visitor counts as one address.
- `ui.Progress(value=50)` drew a full bar without a word. The value is a
  share from 0 to 1, and one above 1 is now a framework warning.
- A file that was chosen in a form's file field, or attached in a chat,
  and never sent stayed in the session until it ended, and counted
  against its storage for that long. It now goes when its form or chat
  is no longer on the page. A file that was sent, or that a
  `ui.FileUpload` took, is the app's as before. A session that had ended
  still listed its files, and lists none now.
- The copy button of a code block, in a `ui.Code` and in Markdown, lay
  over the end of a long line. The line now goes under it.
- A chart of a few bars drew them as slivers with wide gaps between
  them. A bar is now wider the fewer there are, up to three times what
  it was, and a chart of twelve bars or more is as before.
- `s.params` was typed as text for every value, so a type checker
  refused `ITEMS[s.params["id"]]` on a page at `/items/{id:int}`, where
  the value is a number. A value is typed as whatever its converter
  makes of it.
- A table's `date` column showed a day without a time as the day
  before, in every time zone west of UTC. A `date` from Python is such a
  day.
- A `ui.ScrollArea` printed only the rows in view. It prints its whole
  content now, as a table with a `height` does.
- `ui.Custom(on_event=...)` heard nothing. The handler was only reached
  by an event named `event`, and got its payload without the name. It
  now gets `(name, payload)` for every event that `events` has no
  handler for, as the manual says.
- A number typed into a `ui.NumberInput` outside its `min` and `max` was
  sent as typed. It becomes the nearest end on Enter and when the field
  is left.
- A `ui.Dialog` or a `ui.Sheet` that was open and hidden, or in
  something hidden, still showed. It stays closed.
- A table's handler got a rounded number for a row whose key is a whole
  number past 2^53, which is how a browser reads it. It gets the key as
  the page gave it.
- A `ui.Row` as the `footer` of a `ui.Card` kept its children together,
  whatever its `justify` said. A row, a stack or a grid in a card's
  footer is now as wide as the footer.

### Features

- A handler gets a value its component could have sent. The session
  holds what a tab sends against the component as the page drew it. A
  choice has to be on offer and not disabled, a number inside `min` and
  `max`, text within `max_length`, and a table's row one of its rows.
  Anything else is not heard, and a line in the log says why. From a
  list, a choice or a row the page has taken away since is left out and
  the rest is heard. A handler that checked its payload no longer has
  to. What a `ui.Custom` emits is still its handler's to check.
- A component that is hidden or in something hidden takes no events,
  and neither does anything in a `ui.Dialog` or a `ui.Sheet` that is
  closed. Before, a tab could submit a form in a closed sheet. A test
  is as strict as a tab, so one that acts on such a component now fails
  with a `LookupError`.
- A page can be a frame that fills the window, with a bar on top, a list
  that scrolls in the middle and a field that stays at the bottom.
  `ui.Stack(fill=True)` is as high as the window has room and no higher,
  and `ui.ScrollArea(fill=True)` in it takes the height that is left and
  scrolls inside it. Before, only a `ui.Chat` and a `ui.Split` filled a
  page, and `Stack(grow=True)` grew with its content.
- A highlight can be on one row of a table or one value of a chart.
  `s.highlight("orders/1042")` frames the row with that key, and
  `s.highlight("sales/2026-03")` frames what the chart draws for that
  value along its axis, which is the bars, the points of the lines or
  the slice of a pie. It follows the data, so it waits for a row that is not there
  yet, and with `scroll=True` a table turns to the row's page and
  scrolls to it. `s.outline()` says which rows and values are
  highlighted. Before, a highlight was on a whole component or a field
  of a form, so an assistant could point at a chart and not at the month
  it was talking about.
- `ui.ScrollArea(stick_to_end=True)` opens at its end and stays there as
  rows arrive, for messages or a log. A reader who scrolls up is left
  where they are.
- `s.timezone` is the time zone of the viewer's browser, as a
  `zoneinfo.ZoneInfo`. The tab names it when it connects. Before, an app
  had only the server's clock. `at.astimezone(s.timezone)` shows a time
  that is kept in UTC on the viewer's clock, and
  `datetime.now(s.timezone).date()` is the viewer's today. It is `None`
  when the zone is not known, and a test gives one with
  `open("/", timezone="Asia/Tokyo")`. millwork now depends on the
  `tzdata` package, which has the zones where the system has none, on
  Windows and in a container image without them.
- `ui.Link(badge=)` shows a count or a word after a link's label, at the
  end of its row in a sidebar, as `ui.Tab` has. Unread counts had to go
  into the label's text.
- `page.submit(field, text)` in a test types text into an `Input` or a
  `Textarea` and enters it, with Enter or with Ctrl+Enter in a
  `Textarea`. The field gets what a tab sends then. That is the text to
  `on_change` when it has one, the text to `on_submit`, and from a field
  with `clear_on_submit` its new, empty value to `on_change`. A test that
  sent the `submit` event alone kept a draft in state that a browser had
  emptied.

### The manual

- Inputs says that a field with `clear_on_submit` and an `on_change`
  reports its empty value after the Enter, so a draft kept in state is
  emptied without the handler doing it.
- Layout has a new section, "A page that fills the window", that builds
  such a frame.
- Feedback's section on highlights ends with one on a bar of a chart and
  one on a row of a table.
- Chat's table of the parts of a reply has `reply.tool`, and the chapter
  says that a picture in a reply's Markdown is fetched from its address.
- Testing says that the `FileRef` from `page.upload` on a form is the
  value of its file field in the draft.
- Inputs has a section, "What a handler gets". Access rules says that
  hidden and closed take no events and that folded still does.

## 0.4.1

### Bug fixes

- `millwork reference` left out what 0.4.0 added: `s.highlight`,
  `s.outline`, `s.focus`, `s.named`, `s.follow`, `mw.Signal`, `app.spawn`
  and, for a test, `page.outline`, `page.marks`, `page.touch` and
  `page.time_out`. They are in it now.
- In the reference, `s.ask`, `s.confirm`, `s.navigate_to` and `s.end`
  were written with the session as their first argument, as
  `s.ask(s, component)`. And an argument that is given by name only was
  not marked as one: `s.outline(*, within=None, ...)` read as if
  `within` could be given by place.
- Work that a handler started with `app.spawn` ran as that handler's
  session for as long as it ran. `mw.session()` in it gave that session,
  also after the session had ended, and the session stayed in memory
  until the work was done. Work started inside a task reported its
  progress as that task. The work is the app's now, whoever started
  it, and has no session and no task. `app.spawn` said it was called
  from a startup hook, and says now that a handler may call it too.
- A handler that did nothing but start work with `s.spawn` or
  `app.spawn` was warned that it had changed nothing.
- What a custom component asked for with `request` came back wrong when
  the handler returned a list. Every list was read as the options of a
  `ui.Combobox`, so a list of numbers or of rows failed with "The
  request failed.", and a list of strings came back as
  `{"value", "label"}` objects. A list now comes back as the handler
  gave it, and only what a `Combobox`'s `on_search` returns is made
  into options.
- A tab could ask any handler on a page with a request, which ran it
  outside its turn with nothing checked. A form's `on_submit` got the
  draft as the tab sent it, not validated, also on a form that was
  read-only, and a button's `on_click` ran while another handler was
  at work. A request now reaches a `Combobox`'s `on_search` and the
  handlers in a custom component's `events`, and no other.
- `ui.Form(layout=5)` drew one column. A form took any number and had
  columns for 2, 3 and 4 only. It now has 1 to 12, as `ui.Grid` has, and
  another number is refused when the form is made.

### Features

- `millwork reference <words>` looks one thing up. It prints the entry
  of the reference and the sections of the manual that are about it,
  examples included, up to a few thousand characters, and names what
  else matched with the command that gives each whole.
  `millwork reference ui.Table` asks by name,
  `millwork reference shared data` by what it is about, and
  `millwork reference modal` or `st.button` by what a thing is called
  elsewhere. A mistyped word is read as the one it is close to.
  `components/feedback#toast` gives one section and
  `components/feedback.md` a page. `--chars` sets how much is printed,
  and `--index` lists every name without what is said of it.
  `millwork reference` alone prints the whole reference, as before.
- The manual's search box finds a section by what the thing is called
  elsewhere, and by a word in another of its forms, as "shared" for
  "share". It looks for whole words now, with the last one found while
  it is still being typed, so "load" no longer finds "upload".
- In a test, `page.request(node, name, payload)` asks a handler and
  returns its answer as the tab would get it. That is what a custom
  component does with `request`, and a `ui.Combobox` with `on_search`
  under the name `"search"`.

### The manual

- The Welcome page's first sentence reads as it should.
- In Feedback, the example for highlights has the buttons that set a
  highlight on top, as buttons, and what they point at in a card under
  them.
- In Accessing the session, the section on the page as data is a third
  of its length, with what is in the outline and what is not in a table.
- Where a handler waits on a task or on `s.ask`, the manual and the
  reference say what happens meanwhile, that other handlers run and the
  page stays live, where they said that the handler "lends its turn".
  `s.navigate_to` said the same and says now that the handler goes on
  once the session is on the next page.
- Custom components and the reference say what a test sees of one: the
  props it was given in `props=` are the node's own props, and
  `page.event` sends one of its events.
- Custom components has a section on `request`, with which handler it
  reaches, what the handler may return, and that the page is not drawn
  for it. Another says how a component with many rows stays fast.
- Testing says how to read the file a download sent.
- A table's `tones` function was said to get "the cell as the table
  shows it". It gets the value before the column's `format`, and Data
  and the reference say so.
- Form says what `layout` takes.

## 0.4.0

### Bug fixes

- What a handler did was drawn about 50 ms late. The page was drawn
  50 ms after any change, so that changes close together became one
  patch, and a press waited that out like everything else. The page is
  now drawn as the handler ends, or 50 ms after the end of the drawing
  before it when that was more recent. What is typed into a `ui.Input`
  or a `ui.Textarea` is drawn within 50 ms as it was, since the field
  shows it already, and so are a task's reports and `s.refresh()`. A
  task that a handler starts shows as running at once, where one that
  was done within 50 ms showed nothing before. A test sees what it saw:
  in `millwork.testing` the end of a handler waits like any other
  change.
- A page that a handler left with `s.navigate()` could be drawn once
  more on its way out, and failed when the handler had left state the
  page could not show. It happened when a drawing came due while the
  handler was still running: a question, a task or `s.refresh()` more
  than 50 ms before it left.
- `s.reset(key)` took the keyboard out of the field it reset. A field
  that its own `on_submit` reset got the first entry and none after.
  The keyboard now stays where it was.
- An Enter that takes a word from an input method, as in Chinese,
  Japanese and Korean, submitted a `ui.Input` with the text as it stood.
  It is left to the input method now.
- `s.reset(key)` did nothing for a keyed component in a slot, a button
  in a dialog's footer for one. The server now works out what a key
  names, by the rule the test harness has, and tells the tab.
- `s.print()` from a page's `connect` hook opened the print dialog only
  after the next press. It follows the page now.
- `hidden=True` on a `ui.Tab`, a `ui.AccordionItem` and a page's
  `ui.Sidebar` hides it. A tab strip, an accordion and a page drew those
  themselves and showed a hidden one all the same. A hidden tab has no
  place in the strip, which does not open on it, and keeps what is in
  it.
- A form, an input or a tab strip that stands in the same place on two
  pages carried what the browser kept of it from one to the other: text
  typed into a form on `/orders/1` showed on `/orders/2`. The body of a
  page starts over on another path now. A sidebar, an assistant and the
  header keep how they are, and a navigation to the same path with
  another query keeps everything.

### Features

- `ui.Input(clear_on_submit=True)`, and the same on `ui.Textarea`,
  empties the field in the browser at the Enter that submits it, for
  entries that follow each other: codes from a scanner, lines for a
  list, messages. A handler that empties a held value or calls
  `s.reset` does so a round trip later, on top of what was typed in
  that time: at 100 ms between entries and a round trip of 120 ms,
  codes came through cut short or joined.
- `s.focus(key)` puts the keyboard in a component, or in the first thing
  in it that takes the keyboard. It happens once the page has been drawn
  again, so a handler can open a dialog and name a field in it, and one
  that calls `s.navigate` first names a field of the page it goes to.
  After `s.ask` or `s.confirm` it keeps the keyboard from going back to
  the button that asked. `s.named(name)` gives the ids a name stands
  for: a key, an id, or the end of an id such as `one/qty` for one of
  several with the same key.
- `s.highlight(name, color)` puts a frame around a component for the
  person to find it, for an assistant that answers how something is done
  by pointing at it. A color of the theme or a hex code, `style=` solid,
  pulse or trace, `step=` for highlights that show one after the other,
  `seconds=`, `label=`, `scroll=` and `page=` for one on another page. It
  goes when the person gets to the component. `page.marks`,
  `page.touch()` and `page.time_out()` in a test.
- A field of a `ui.Form` has a name, the form's key, a slash and the
  field's, as `order/amount`, which `s.focus` and `s.highlight` take.
- `s.outline()` gives the page as data: what it holds for the person,
  said by each of its components, as a structure or with
  `as_text=True` as text, for an assistant in the app to read. Each
  kind of component says what a person reads on it and nothing else it
  was sent: a table the columns it shows and the first rows it was
  given, a chosen option its label. A hidden component is not in it,
  nor a password, nor the props of an app's own component. A
  closed dialog is in it and says so, and a group says that it is
  folded, or that it may be where the browser keeps that.
  `page.outline()` is the same in a test.
- `autofocus=True` on `ui.Input`, `ui.Textarea` and `ui.NumberInput`
  puts the keyboard in the field whenever it is put on the page: when
  the page opens, after a reload, in a dialog as it opens.
- `mw.Signal`, for data that sessions share. The data stays where the
  app keeps it, in an object of its own or in a database. A page
  follows a signal with `s.follow(signal)`, the code that changes the
  data fires it with `signal.fire()`, and every session that follows is
  drawn again. Following lasts while the session is on the page. A
  signal carries nothing, can be fired from a handler, a task or a
  thread, and reaches the sessions of its own process.
- `app.spawn(coroutine)` runs work for as long as the app does, a
  listener on a database for one. It is stopped before the shutdown
  hooks run, and `TestApp.shutdown()` stops it in a test.
- A way to retire a spelling without breaking an app. The old spelling
  keeps working for one minor release and warns with a
  `MillworkDeprecationWarning` that points at the app's line, names the
  release that drops it and says what to write now. `millwork run` logs
  each one, once for every line that causes it. Nothing is deprecated yet.

### The manual

- Development has a section on deprecations, with the pytest setting that
  makes a test fail on one.
- Accessing the session has a section on data that sessions share. Its
  example listens to a database once for the process, where it had a
  listener for every session. Testing shows two sessions in one test.
- The hosting checklist says what happens to a tab whose connection drops
  when there is more than one replica, and that cookie affinity in the
  load balancer brings it back to its session.
- Feedback has a section on highlights, with the three ways to draw one
  and a tour in steps to try.
- Accessing the session has a section on the page as data: what
  `s.outline()` says of a page and what it leaves out.
- Inputs says how the keyboard is put in a field, with `autofocus=True`
  and with `s.focus`.
- Lists and keys says what the browser keeps of a page and when that
  ends, and that `hidden=True` is no way to keep something from the
  person, since it is sent all the same.

## 0.3.3

### Bug fixes

- Typing into a text field whose value the page holds, a `ui.Input`,
  `ui.Textarea` or `ui.NumberInput` with `value=`, could lose letters
  or whole words. The server's answer to what was typed came back a
  moment later and replaced the field's text, with it whatever had been
  typed since. It took a pause of between a quarter and three tenths of
  a second between two words. A field now keeps what was typed after
  the value it sent, and still takes any other value the server gives
  it.
- A text field whose value the page holds kept its text when a handler
  cleared the value right after the typing, as a Post button pressed at
  once does, or Enter in the field. The page held an empty value while
  the field showed the text, and the next keystroke sent the old text
  again. The field is now told.
- Open on a `ui.FileCard` with a session file left an empty tab and
  saved the file. It now shows a PDF, a picture that is no SVG, plain
  text, sound or film in the new tab, and saves any other file without
  opening one.
- `ui.Download` and `s.download` with bytes, text or a path, given as
  they are or made by a callable, kept a copy in the session for every
  press. A button pressed often
  enough used up the session's storage, and every download after that
  failed. The copy is now forgotten once the tab has it.
- **A file is no longer kept where it was before.** The `FileRef` that
  `s.download` returns for bytes, text or a path is good until the tab
  has the file. To keep a file in the session, make it
  with `s.files.add` and download that.
- `ui.Stack(divided=True)` drew no rules. There is now a rule between
  each two children that show.
- A custom component that imported a lucide icon the bundle does not
  carry got nothing for it, and failed with React's "error #130" when
  the icon was first drawn. It now fails when it is loaded, and names
  the icon.
- A task that failed was logged as an error with its traceback even
  when a handler was awaiting it and dealt with the failure. That is
  now one line. Any other failure is an error as before.
- A chat reply that raised sent the exception's own words to the tab as
  part of the reply, and so did a step that raised. Such words can name
  a table, a host or a path. The tab now gets "Something went wrong." in
  their place, and the log has the exception as before. In debug mode
  the words are sent as they were. A handler that wants words of its own
  catches the exception and calls `reply.error`.
- With more than one OAuth provider, the default login page gave the
  button of an intent to the first provider only, and two such buttons
  on a page of the app's own read the same. Every provider now has the
  button, and it names its provider, as in "Try the demo with Google".
  The words are a new theme string, `intent_with`.
- A theme font given as a `url` to a font service was blocked by the
  page's own security policy, so the font never loaded. The policy now
  lets the service's stylesheet and font files in. The reminder that
  such a font calls a third party was logged on every page view, and is
  logged once.
- `Auth(providers)` was typed as a `list[Provider]`, so a type checker
  refused a list of `OAuth` providers. It takes any sequence of them.
- A chart stayed behind its gray placeholder for three tenths of a
  second at the least, however soon its code arrived. On a repeat visit,
  where the code comes from the browser's cache, that was most of the
  wait. A chart is now drawn as soon as its code is there.

### Features

- `animate=True` on a `ui.BarChart`, `ui.LineChart`, `ui.AreaChart` or
  `ui.PieChart` lets the chart draw itself when it is first shown. Bars
  grow from the baseline, a line is drawn from its first point and a pie
  sweeps around. When the rows or the series change, the marks move
  from the old values to the new. It is off unless asked for. A reader whose system
  asks for less motion gets the chart at once, and a page that is
  printed has its charts as they are at the end.

- Six icons join the ones the bundle carries, which makes 150: `euro`,
  `file-search`, `files`, `message-square-plus`, `reply` and `user-pen`.

### The manual

- Charts has a section on motion, with an example.
- Custom says which lucide icons a component can import.
- Inputs says why a send button stays enabled, and what a `ToggleGroup`
  sends when its pressed button is pressed.
- Files says what Open on a `ui.FileCard` shows and what it saves, and
  how long a download's copy is kept.
- Tasks says how a failed task is logged.
- Testing says that a `TestApp` runs the app's startup hooks.
- Chat says what a reader sees of a reply that raised.
- Admitting users says what an intent's button reads with more than one
  provider.
- Hosting checklist says where a page's stylesheets and fonts may come
  from, and what an app with a policy of its own has to add for a font
  service.

## 0.3.2

### Bug fixes

- In a test, `page.event` refused an event of a `ui.Custom` with
  `hidden=True`, though a tab keeps a hidden component running and the
  server takes what it emits. A custom component's events are now taken
  whether it shows or not.
- In a test, `page.upload` to a hidden `ui.FileUpload` and `page.send`
  with files to a hidden `ui.Chat` stored the file before the action was
  refused, and an upload to a hidden `ui.FileUpload` without `on_upload`
  was taken. Both now raise `LookupError` before anything is stored.
- `ui.DropdownMenu` dropped the `tooltip` of its trigger button, so a
  trigger that is an icon alone had no hint on hover and no name for a
  screen reader.
- The `choices` of a `ui.Form` field ignored what a `ui.Option` carries
  beyond its value and label. A disabled choice could be picked and
  submitted, no icon was drawn, and an Option without a label drew an
  empty choice. A choice now keeps its `icon`, `description`, `group`
  and `disabled`, and the form's `select`, `radio`, `toggle`,
  `multiselect` and `checkboxes` widgets draw them. An icon name the
  bundle does not have fails when the page is built, as it does on an
  Option.
- A bare value in a form's `choices`, as in `{"choices": ["a", "b"]}`
  under `labels` or `overrides`, drew an empty choice. It is now a
  choice with the value as its label.
- A form's `toggle` widget on a field that holds a number or a boolean
  never showed which choice was pressed, though the draft held it.

### The manual

- Layout describes `ui.Page(max_width=)`, which takes a CSS length.
- Testing says where a chart's rows are on a found node.
- Form says what a field's `choices` take and which widget draws what.
- The header shows the version of millwork the manual describes, beside
  the title, as a link to that version's release notes. On a narrow
  screen it is in the navigation panel.

## 0.3.1

### Bug fixes

- A tab could go on running an old bundle against a newer server, after
  a deploy or when a browser restored the page from its cache. It then
  drew what it did not know as a broken custom component, as in
  "custom component SidebarGroup: HTTP 404". A tab now says which bundle
  it runs when it connects, and one that is not the bundle the server has
  loads the page again. It does so once. If the page that comes back
  names an old bundle again, as behind a cache that keeps the page, the
  tab says that the page is out of date and offers a reload.
- On a narrow screen a `ui.Header` kept its links in the user menu,
  behind a picture or a sun, and with `user_menu=False` they were gone
  altogether. A button at the left of the header now opens the links in
  a panel, with the page's sidebar below them when it has one. The bar
  that a page with a sidebar got under its header, for the button that
  opens the sidebar, is gone with it. The panel closes when a link in
  it is pressed and when the page behind it changes. The button's label
  is a new theme string, `navigation`, for an app that translates the
  framework's words.
- A `ui.Table` took rows that shared a `row_key`, or had none in that
  field, and ticking one of them ticked them all. Keys are now compared
  as a browser holds them, so 1 and 1.0 are one key, and so are two
  whole numbers too large for a browser to keep apart. A table that only
  shows its rows goes by their position when the field does not tell
  them apart, so the rows of a query's result need no key.
- **A page can now fail where it drew before.** A table that selects,
  opens or acts on a row, or is given `selected`, raises `ValueError`
  for rows that share a `row_key` or have none, and the error names the
  rows. Such a table drew before and acted on the wrong row. Give it a
  `row_key` whose values tell its rows apart.
- A chart in a `ui.Tab` that was not open put a warning in the browser's
  console, twice, about a width and height of 0. A chart is drawn once
  its box has a size.
- The development warning for a list without keys fired for a fixed row
  of children with one of them left out by `x if shown else None`. It
  now counts places, so it fires for children made from data.
- A label on a chart was cut off where it reached the edge: the value
  above the tallest bar, the value after the longest lying bar, and a
  series name longer than a few letters at the end of its line. A chart
  with `labels=True` keeps the room its labels take.
- A component in a chat reply, a table say, was held to the width a
  reply's words keep, 85% of the thread. In an `ui.Assistant` window
  that cut a table of three columns short. A component in a reply now
  gets the width of the thread, and the words keep their measure.
- A page function written to take a path's parameters, as in
  `def job(s, job_id)`, failed when the page was first drawn, with a
  `TypeError` about a missing argument that said nothing of where the
  parameters are. `@app.page` now refuses such a function when the app
  is built, and the error points at `s.params` and the page's connect
  hook.
- `ui.Combobox` was missing from `millwork.ui.__all__`, so
  `millwork reference` and `llms.txt` left it out.
- A `ui.Combobox` with `allow_custom=True` stopped filtering its options,
  so all of them stayed listed whatever was typed. The options filter as
  in any Combobox, and a last row, Use “…”, takes the text as typed.
  Typing the name of a disabled option and leaving the field no longer
  chooses it, and leaving the field after a choice no longer sends the
  choice a second time when the handler is slow to answer.
- `ui.Card(tone=)` drew nothing for `primary`, `success`, `warning` and
  `destructive`. The tone set a border color on a card that has no
  border. It now colors the card's edge.
- A click on a checkbox, a button or any other control inside a
  `ui.Card` with `on_click` also ran the card's handler. So did a choice
  from the menu of a `ui.FileCard` with `on_click`. A press on a control
  inside is now that control's alone. A drag is no click on the card,
  whether it selects text, moves a slider or a handle, or starts in a
  field and ends beside it.
- A `ui.Card`, a `ui.Image` and a `ui.FileCard` with `on_click` could not
  be reached by keyboard. They take focus, and Enter or Space clicks
  them.
- A checkbox, a switch or a radio button in a `ui.Floating` with
  `draggable=True` could not be clicked, and dragging a slider in one
  moved the panel.
- `s.ask` with a `ui.Form`, or anything else that is no dialog, drew it
  at the bottom of the page, out of sight on a long one, while the
  handler waited. A question that brings no `ui.Dialog` or `ui.Sheet` of
  its own is now shown in a dialog. A `ui.Sheet` given to `s.ask` stayed
  closed, and now opens. The Cancel button of a form given to `s.ask`
  did nothing, and now answers None.
- Stop did nothing on a `ui.Chat` that was disabled, which an app does
  while a reply runs, so the reply could not be stopped. Its thumbs and
  message actions did nothing either, and its suggestions, Edit and
  Regenerate could be pressed and did nothing. A disabled chat starts no
  reply, so those three are switched off. Its reply can still be stopped
  and rated, and a message's actions still run.
- The Cancel button of a `ui.Form` with `read_only=True` or
  `disabled=True` did nothing. Such a form takes no submit, and it can
  still be left.
- On Windows with Python 3.12, an `Auth(recheck_every=)` of 15 ms or
  less asked `recheck` a hundred times a second. An answer is kept for
  two steps of the clock at the least.
- In a test, `page.click` on a `ui.Checkbox` or a `ui.Switch` did nothing
  and the test passed. A click turns one with `checked` to its other
  value. One with `default_checked` keeps its value in the browser, so
  the click says to use `page.change` with the value.
- In a test, `page.upload` of a file that was refused never ran
  `on_reject`. A `ui.FileUpload` with `on_reject` is now told, with the
  reason a browser shows, before `upload` raises
  `millwork.files.Reject` as it did.

### Features

- `ui.Download` takes `size`, as a Button does, so it fits a row of small
  buttons.
- Enter picks the first match in a `ui.Combobox` with `options` and in a
  `ui.MultiSelect`. The first row is lit while typing. Before, Enter
  took a row only after moving to it. A MultiSelect lists what can still
  be added while there is text, so Enter never takes a chosen item away,
  and Enter with text in the field no longer submits the form around it.
- A test fails on an action the page does not take. `page.click`,
  `page.change`, `page.submit`, `page.send`, `page.upload` and
  `page.event` raise `LookupError` for a node that has no handler for
  the event, for one that is disabled or hidden, for a button that is
  loading, and for a submit of a read-only form. These used to log a
  line and pass, so a test could click something dead and assert on
  nothing. A test that did so on purpose now expects the error with
  `pytest.raises(LookupError)`.
- A test's uploads go by what the component allows, as a browser's do.
  `max_size_mb` and a chat's `accept` are checked, `page.upload` to a
  form refuses a `field` that is no file field, `page.send` with `files`
  to a chat without `attachments` is refused, and a `ui.FileUpload`
  without `on_upload` keeps the file and sends no event. A test that
  relied on one of these passing now gets `millwork.files.Reject`.
- A component's `icon` given as a file under `/public/` that is not in
  the public folder gets a development warning when its page is drawn.
  The page draws nothing in its place, which is easy to miss.

### The manual

- Deployment says what a tab does when a new version is put in place.
- Routes and middleware no longer calls `App` a Starlette application.
  What a server runs is `app.asgi`, and Testing shows a route tested on
  it.
- Tasks says what `await task` raises when the task was canceled, ran
  past its timeout or failed.
- Navigation says where a header's links go on a narrow screen.
- Feedback shows `s.ask` with a form and says where the question
  appears.
- Testing says what a refused upload does in a test, and what an action
  the page does not take does.
- Layout, Files and Inputs say what a clickable Card, Image and FileCard
  do with the keyboard and with a press on a control inside, and how a
  Combobox and a MultiSelect take typed text.
- Files says that a phone without a PDF viewer shows an empty frame.

## 0.3.0

### Bug fixes

- A click right after typing could reach Python before the text. A field
  holds a change for a moment so that typing is not a message per key,
  and a button pressed within that moment sent its click first, so the
  handler read what the field held before. What a field is holding now
  goes out ahead of anything else the tab sends: a click, a move to
  another page, an answer or an upload.
- Two events sent one right behind the other could be handled in the
  wrong order in an app with `Auth(recheck=)`. When the user was due to
  be checked again, the first event asked and waited for the answer, and
  the second found the answer there and went ahead of it. A click sent
  behind a change to a field then ran before the change. Events now pass
  one at a time, in the order they came in, on their way to their turn.
- On Windows with Python 3.12 a session in an app with `Auth(recheck=)`
  could keep the server busy for up to 16 ms each time its user was due
  to be checked again. The clock there moves in steps of that length, and
  the timer that asks was called a step before the answer in hand ran
  out. It found the answer good and set itself again, round and round
  until the clock moved on. An answer now counts as run out when less
  than a step of the clock is left of it.
- A `ui.Grid` inside a `ui.Grid` took the outer one's column counts for
  the widths it gave none for. A grid asking for four columns from `md`
  showed three on a wide screen, inside a grid that set three at `lg`.
- A chart with `format="integer"` repeated labels on its value axis for
  small counts, reading 0, 0, 0, 1, 1, 1. An axis whose labels show no
  decimals, counts and money, now steps by one at the least.
- `ui.Form` ignored `rows` in `overrides`, so a textarea in a form kept
  its default height.
- A handler made with `functools.partial` had its shape checked again on
  every render, where a function or a lambda is checked once. A page of
  three hundred such handlers took twice as long to build.
- The `icon` of a `ui.Option` was drawn by `ui.ToggleGroup` alone. A
  Select, a Combobox, a MultiSelect, a RadioGroup and a CheckboxGroup
  took it and showed nothing. It now stands in front of the option's
  label in each of them: in the list, in the closed field of a Select for
  the option that was chosen, and in the chips of a MultiSelect.

### Features

- `App(identify_visitors=True)` gives every browser an id, and
  `s.visitor.id` is that id in every session the browser opens, signed in
  or not. An app without sign-in had nothing to say whose a thing was
  once it was kept outside the session, where another tab can find it.
  It now saves the id with what it keeps and checks it when loading. The
  id comes from a signed, `HttpOnly` cookie named `mw_visitor` that the
  first page load sets and that lasts for the browser's session.
  millwork keeps nothing under the id, and an app that does not ask sets
  no cookie. A `secret` given to an app that asks is 32 characters or
  more, as with sign-in.
- The visitor and the user are separate. `s.user` is the person and
  `s.visitor` the browser, so an app with sign-in can log both. An id is
  good for one sign-in. The browser gets a new one when someone signs in,
  and again when they sign out or their sign-in ends, so nobody is the
  visitor the last person on that browser was.
- A route or a mount of the app's own finds the visitor in
  `request.state.visitor`, next to `request.state.user`, so a download
  link can check an owner the way a page does. It is `None` for a browser
  that brought no id, and for a request from another site's page that
  changes something.
- `TestApp.open(path, visitor="a")` opens a page from a browser with that
  visitor id. Two pages opened with the same one are two tabs of it.
- `mw.Visitor` is the type of `s.visitor`.

- An icon can be a file of the app's own. Every `icon` takes the path of
  a file under `public/`, such as `icon="/public/icons/rocket.svg"`, next
  to the names of the bundle's icons. An SVG is drawn in the color of the
  text around it, like the bundle's icons, so it follows the theme, a
  tone and dark mode, and a PNG, WebP or JPEG is drawn as it is. The path
  is checked when the component is made. It starts with `/public/`, holds
  no segment that starts with a dot, and ends in a kind of image, so one
  that comes from data cannot lead out of `/public/`. The file is the
  browser's to fetch, and is never read by the server or put into the
  page as markup.
- `ui.Icon(name)` places an icon on its own, with a `size`, a `tone` and
  a `label` for someone who cannot see it.
- `ui.Input` and `ui.Textarea` take `counter=True`, which shows under the
  field how many characters it holds, against `max_length` when there is
  one, and in the destructive color once the field is full. A text field
  of a `ui.Form` gets the same with `overrides={"/notes": {"counter":
  True}}`.
- `ui.lazy` makes a part of a page lazy, so that it is kept up to date
  only while its tab is open. It goes on a function that returns a
  component, and a call of it goes into a `ui.Tab`, as in
  `ui.Tab(history(s), id="history", label="History")`. The function runs
  when the page is first drawn and then at every render in which its tab
  is the open one. While another tab is open the part stays in the
  browser as it was when the tab was left, with what was typed into it,
  and a render skips it.
  A page of five tabs with sixty cards each renders in 1.9 ms that way,
  against 8.7 ms with every tab built. Before a handler in a closed
  tab's part is called the part is drawn again, so what is called is
  the page as it is now.
- In a test, `page.change(tabs, "history")` opens a tab of `ui.Tabs` by
  its id, whether the tabs keep their own choice or the page does. An id
  that is no tab, or a tab that is disabled, is refused.
- Drawing a page takes less of the server's time. Turning the components
  of a page into what is sent looked at every prop of every component,
  the ones nobody gave included, at full length. A prop that still holds
  what its class gives it is now passed on at a glance. A page of nine
  hundred components went from 9.3 ms to 4.5 ms for that part of a
  render, with the same result.

### The manual

- A new page, Visitors, on what the id is, how to pin what an app keeps
  to it, and what it is no good for. Sessions, App options, the Hosting
  checklist, Sign-out and cookies and Testing point to it.
- Layout has a section on lazy parts, with what they are for, what a
  lazy function may do and what does not belong in one.
- Sessions says what `s.connected` is, which was there and written down
  nowhere, and the reference lists it.
- Testing and Custom components say how a custom component is tested:
  its props are found as they were given, and its events are sent by
  name with `page.event`.

## 0.2.4

### Bug fixes

- The button of a `ui.Assistant` came back somewhere else after the window
  was opened and minimized without being touched. The window kept a place
  of its own, and it was pushed inside the screen when the button sat too
  high for it, so minimizing put the button at a corner it had never been
  in. The window now opens from where the button is every time and keeps
  only its size. Minimized, the button is where it was, and it moves to
  the window's near corner only once the window has been dragged or
  resized.
- A page function that raised before anything was shown left the tab on
  "Loading…" for good, after a toast, and one that raised after a
  navigation left the old page on screen under the new address with
  buttons that did nothing. Both now get a failure page in the frame of
  the not-found page, with a button that draws the page again. The page
  takes its place as soon as it renders, a reload tries it again, and in
  debug mode the exception is on the failure page. A test that opens such
  a page with `strict=False` finds the failure page and no toast in
  `page.errors`.
- `ui.Floating` with both `draggable=True` and `resizable=True` could not
  be resized, because a press on its edge did nothing. It resizes from
  the edges and is dragged from anywhere else.
- A `ui.Assistant` on a phone lost what was typed in it when its sheet was
  closed. The sheet keeps what it holds.
- The window of a `ui.Assistant` took its first size from the browser
  window as it was when the page loaded, so a page opened in a small
  window kept a small assistant after the browser was enlarged. The size
  is fitted when the window opens.
- Escape minimized every open `ui.Assistant` on the page, wherever the
  focus was, and also when a search field in the window used the key to
  clear itself. It minimizes the window that has the focus, when nothing
  inside had a use for the key.
- A `ui.Assistant` whose `open` is Python's, closed from Python after its
  window was dragged, left the button behind. The button follows the
  window however it is closed.
- `ui.Code(wrap=True)` did not wrap a long text without spaces.
- A clearable `ui.Input` lost the focus when its clear button was pressed.
- A password field showed two reveal buttons in Edge, the browser's and
  the field's. The browser's is hidden.
- A search field with `clearable=True` showed two clear buttons in
  Chromium browsers once it had focus. The browser's is hidden there.
- A password that is shown is no longer spellchecked. Shown, it is a text
  field to the browser, and a browser may send what it checks to a
  service.
- A text that is not a date in a table's `date` or `datetime` column, an
  empty one included, replaced the whole table with an error. It is shown
  as it came now, and an empty one is a dash.
- An empty text in a table column with the `code`, `badge` or `link`
  format drew an empty pill or nothing at all, and in a number format an
  empty cell. It is a dash now, as a missing value is, and so is a text
  of only spaces.
- `ui.Stat(trend=)` is typed to take any numbers, so a type checker
  accepts a `list[int]`.

### Features

- `ui.Assistant(pinned=True)` keeps the button in its corner. It cannot be
  dragged, and the window always opens from there and folds back to it.
  The window is still dragged and resized.
- `ui.Input` and `ui.Textarea` take `spellcheck`. `False` turns the
  browser's spellchecker off for text that is not prose, `True` keeps it
  on however long the text gets, and left alone it is on until the field
  holds more than 5,000 characters.
- 45 more icons, for 144 in all: activity, award, book-open, box,
  briefcase, bug, building-2, camera, cpu, credit-card, dollar-sign,
  file-code, flag, flask-conical, gauge, git-branch, globe, hard-drive,
  heart, layout-dashboard, layout-grid, lightbulb, line-chart,
  list-checks, log-in, map-pin, monitor, package, phone, pie-chart,
  rocket, rotate-ccw, server, shield, shield-check, shopping-cart,
  sliders-horizontal, target, timer, trending-down, trending-up, truck,
  undo-2, user-plus and wrench.
- `ui.Tone` is part of `millwork.ui` by name, for an app that keeps a
  table of tones. `millwork reference` lists it, and lists `p.log()`.
- Bundle packages updated: lucide-react 1.61 and Vite 8.3.5.

### The manual

- Sessions says that a session is one tab, and that what another tab or
  a later visit should find lives in storage the app brings.
- Tasks says that canceling stops a coroutine at once, and that `check()`
  is for work in a thread.
- Sessions says that a sheet or a dialog whose `open` is in the state is
  open again after a reload.
- Error pages describes the failure page.

## 0.2.3

### Bug fixes

- Pasting a long text into an input or a textarea froze the tab for
  seconds, or for good. The browser's spellchecker marks every word of a
  change, and its cost grows faster than the text. A text field now turns
  spellchecking off once it holds more than 5,000 characters and back on
  when it shrinks below that, so a long paste lands at once. A `Textarea`
  also no longer grows past the viewport: it follows `rows` unless
  `autosize=True`, and then stops at most of the window's height and
  scrolls inside.

### Features

- `ui.Input` takes `max_length`, as `ui.Textarea` does, to cap what can be
  typed or pasted into it.
- `ui.Assistant` is a round button in a corner of the page that becomes a
  window, for a chat that should be at hand on every page. The window
  grows from the button's corner, gives its child its height, is dragged
  by its header and resized from any edge, and folds back into the button
  when minimized. The browser remembers where both are, and on a phone the
  window is a sheet. `ui.Floating` is the plain form: children pinned in a
  corner, draggable and resizable when asked, never past the edge of the
  browser window.

## 0.2.2

### Features

- `ui.SidebarGroup` folds a set of sidebar links under a label. It opens
  and closes in the browser unless `open` is given, in which case
  `on_toggle` reports the click. `collapsible=False` makes it a plain
  heading over its links.
- A link in `ui.Markdown` to a path of the app opens that page on the
  session, as `ui.Link` does. A link to anywhere else opens a new tab, as
  before.

### The manual

- The App chapters are gone, and in their place are short pages in
  groups: Pages, State, Sign-in and Running, with Theming and Testing on
  their own and a Quickstart next to the Welcome. Each page ends with the
  next one in its group and cards to the pages that relate to it. The
  sidebar folds each group to its label, with the one you are in open.
  The old addresses redirect.

### Bug fixes

- A page that uses a class the precompiled stylesheet does not have, through
  `cls` or a custom component, waited for nothing and painted before the
  runtime compiler had styled it, then jumped into place. The first such
  page now waits for the compiler, which is a moment on a fresh tab and
  nothing after.
- A page with Markdown on it painted the Markdown's source first, in a
  monospace block, and then the rendered text once the renderer's chunk
  had arrived, which moved everything below it. The first such page now
  waits for the chunk, as it does for the runtime compiler, and draws
  once. A theme's self-hosted fonts are preloaded from the page's head,
  so the text is drawn in them from the first paint.
- A page opened over the session kept the scroll position of the page
  before it, so a reader halfway down one chapter landed halfway down the
  next. A new page opens at the top. The back and forward buttons return to
  where the reader was on that page.
- Two examples in the manual, the navigation row and the chat buttons, ran
  past their panel on a phone. They wrap now, and an example wider than its
  panel scrolls inside it instead of floating over the border.
- A chart example in the manual labeled its series after an app the reader
  has never seen.

## 0.2.1

- The `public` and `components` folders, and a theme given by path, are
  found next to the file that calls `App(...)`, wherever the server is
  started from. Before, they were looked up from the working directory,
  so `millwork run pond/app.py` from one folder up silently lost the
  theme and the custom components. A folder the app names that does not
  exist is now said in the log at startup. A `components` folder next to
  the app file is served from now on, where before only one in the
  working directory was. Code with no file, a notebook cell or the REPL,
  keeps working from the working directory, and an app made by a helper
  in another module finds the folders next to that module, so a helper
  passes absolute paths.
- `cls` and `hidden` on `ui.Custom` are applied around the component, as
  for every other component. Before, they arrived among the component's
  own props and it had to apply them itself, and a component that still
  reads `props.cls` finds nothing there now. A custom prop named `key`,
  `cls`, `hidden` or `on_event` is refused, since it would collide with
  the component's own.
- `ui.Progress(percent=False)` draws a plain meter, without the value
  written out next to the bar.
- In tests, `page.notices` lists every toast with its tone and title,
  where `page.toasts` gives the messages alone.
- A password field has a button that shows what was typed: on
  `ui.Input(kind="password")`, on a form's password field and on the
  sign-in page. Its label comes from the theme's new `show_password`
  string.
- The value axis of a line or area chart now sits where the data is,
  rounded out to its ticks, where before it started at zero. `y_range=(low,
  high)` pins either end, with `None` for one that follows the data, for
  when zero should stay in view. Every chart's axis now has its ticks at
  round steps (10, 20, 30), where they could read 13, 26, 39 before. Bars
  keep their zero baseline.

## 0.2.0

- A page, a route or a mount takes `allow=`, a rule about the signed-in
  user that says who may open it. A rule is a plain function of the user
  and of the path parameters it names. millwork asks it on a page load,
  when a tab connects or comes back, on navigation and for a route, so a
  page cannot be reached around it, and a refused page never runs its
  `connect` hook. `s.can(path)` asks the same rule for a link, and
  `millwork routes app.py` lists who may reach what. Before, the only way
  to keep a page to some users was to raise `mw.Forbidden` in `connect`,
  and a page that forgot to was open to everyone signed in.
- Breaking: in an app with auth, `app.route` and `app.mount` now need a
  sign-in, and a request that changes something must come from the app's
  own origin. Before, they were open to anyone, signed out included. A
  webhook or a health check has to be marked `public=True`. The endpoint
  finds the user in `request.state.user`.
- `Auth(recheck=)` keeps a signed-in user current. The hook returns who
  the person is now, or `None` to end the sign-in, and is asked at most
  once per `recheck_every`, five minutes by default, for page loads,
  routes and open sessions alike. A session whose user changed ends, and
  its tab loads the page again as the person they are now. Before, a
  person kept what their cookie said until it expired.
- A session is resumed after a dropped connection only by the same user,
  unchanged. Before, the same id was enough, so behind a proxy a session
  could come back with the user it started with after `on_login` had
  made them someone else.
- A page is found by its path as the browser spelled it, without what
  follows a `?` or a `#` and decoded once, on a page load and in the tab
  alike. Before, a path the tab sent kept its query in the last parameter
  and its percent-encoding, where a page load had neither, so the two
  could disagree about a parameter.
- A session no longer waits on a socket for anything. What it has to say
  is kept in order and carried to the tab by its connection, so a tab
  that reads slowly holds up its own messages and nothing else. Before,
  one tab that had stopped reading could keep its session open, hold up
  the sessions ended after it, and stall a theme or a component pushed to
  every tab. A tab that is not reading when its session ends holds
  nothing of it after two seconds, and starts a new session when it comes
  back.
- A session that is over runs nothing more. Work started on it after the
  end is cancelled at once, a task the end cancelled does not come back
  through its `on_done`, and nothing after `await s.end(...)` runs in a
  handler or a task of that session, which before went on to its next
  `await`. A handler that waits on a task when its session ends is
  cancelled with it. Before, it was handed `mw.Cancelled` and could go on.
- A page is closed exactly once, by its session and by nothing else. Its
  close hook runs to its end whatever becomes of the handler or
  navigation that was leaving the page, may end the session it is
  closing, and is stopped after thirty seconds, so one that never returns
  cannot keep the server from stopping. A `connect` that is still running
  when its session ends is stopped where it stands, and a `connect` that
  did not return is not followed by a close.
- A page is drawn when its `connect` has returned, also when the hook
  waits on a task. Before, such a page was drawn while it was still
  connecting, and two navigations in a row could connect side by side
  and leave a page that was never closed.
- A request or a chat message cancelled in the moment it arrives is
  forgotten. Before, the request stayed on the session's books, an upload
  behind it could block everything else its tab sent, and the chat stayed
  busy for good.
- Cancelling a task stops it. A task started with `s.later` that had
  already begun was marked cancelled while its work ran on, and a task
  cancelled in the moment it was started stayed running, with whatever
  awaited it waiting for good.
- A tab that reconnects or is loaded again in the middle of a long
  handler gets the page as it was last drawn, at once. Before, the page
  was built anew at that moment, from state the handler had half changed.
- Making room for a new session, and signing out, no longer wait for the
  close hook of the sessions they end. `await session.end(...)` from
  outside the session returns as soon as the session is over, and
  `session.gone` is there to wait on for its page to be closed.
  `s.spawn` returns `None` on a session that is over.
- When the server stops, nothing of a session is left running. Before, a
  `recheck` or an `on_logout` that was being asked went on after it.
- Smaller changes in how a session behaves. What a session said just
  before it ended, and its tab had not yet taken, is not sent, so a toast
  right before `s.end` is not seen. A render whose timer fires while a
  handler holds the turn is drawn as the turn comes free, ahead of the
  handlers waiting in line, where it waited in line with them. A tab that
  has fallen further behind than the session keeps for replay gets the
  page mounted anew. An event that was waiting its turn behind a
  navigation is dropped when it was meant for the page that was left.
  `s.ask` and `s.confirm` answer `None` and `False` at once from a connect
  or a close hook, or on a session that is over, where a question asked
  in a first connect waited for good. `await s.navigate_to(...)` works
  from a handler, which lends its turn, where it waited for its own turn
  before, and returns at once from a connect or a close hook, which the
  session follows once the hook has returned.
- Something an app mounts sees the app's own sign-in. Before, the cookie
  was looked up under a name that included the mount's path, so
  `app.user_for` found nobody there.
- More of the framework's own words come from the theme's strings. A
  table's row count, which read "1 rows", the upload box, the chat's
  placeholder and a union field's "Type" were English whatever the theme
  said. So were the default labels of a form's submit button, a
  `ui.Download` and a pie chart's folded slice, which now follow `save`,
  `download` and `other` until the app sets its own.
- What is wrong with a form field is said in the theme's words, the new
  strings that start with `issue_`, where it was pydantic's English
  sentence. A validator of the model's own is shown with the words it
  raised, without "Value error," in front. An empty field reads as
  required whatever limit it has.
- Why an upload was refused is said in the theme's words, the new strings
  that start with `file_`. A file of a type that is not accepted is told
  "this type of file is not accepted", where the sentence used to start
  with the file's extension.
- `ui.Button(href=)` makes a button that goes somewhere. A page of the
  app opens on the session, and since the button is a real link it opens
  in a new tab on a middle click.
- A `ui.Link` in a `ui.Sidebar` is drawn as a row to press, with its icon
  and the active page set apart. Before, it looked like a link in running
  text and every app styled it with classes of its own. Classes an app
  passes still win.
- `s.print()` opens the browser's print dialog once the page has been
  drawn again, and in print a heading stays with what follows it. There
  is a `printer` icon.
- Where a path fits several pages, the one that is exact soonest wins.
  A literal segment comes before a parameter, so `/orders/new` is found
  next to `/orders/{id}` in either order, a parameter with a converter
  comes before a bare one, and `{rest:path}` comes last. Before, the page
  added first won, so an app that relied on that order for two pages of
  different exactness now gets the more exact one.
- Testing: `page.find` and `page.find_all` take props as keywords,
  `page.find(ui.Button, label="Delete")`, and `page.click` on a link or
  a button with an `href` takes the session to that page.
- A page prints in full. The shell is a viewport-high column whose body
  scrolls, so printing gave one sheet and cut the rest. In print the
  column and its scrolling boxes now run as long as their content, the
  sidebar and header are left out, and a dark page prints light.
- A theme takes a `stylesheet`, the path of a CSS file under `/public/`
  that loads after the theme, for rules the tokens cannot express.
- A dropdown menu grows to fit its longest item. Before, it was as wide
  as its trigger, so long items needed a wide button.
- `ui.Alert` shows its children under the description. Before, they were
  dropped.
- The buttons of `Button(confirm=)`, a menu item's `confirm` and
  `s.confirm` come from the theme's strings, `ok` and `cancel`. Before,
  they said "OK" and "Cancel" whatever the theme. The labels for screen
  readers on a dialog's close button, a toast, the spinner and the
  sidebar toggle follow the theme too, with the new strings `close` and
  `toggle_sidebar`.
- Testing: `page.find` and `page.find_all` take `within=` to look inside
  one node, a component type finds its subclasses, so `ui.Custom` finds
  custom components, and `page.choose(menu, item)` picks an item of a
  dropdown menu.
- A session ends when the sign-in it runs on expires. Its tab leaves for
  the login page and comes back to its page after a new sign-in, and a
  tab on a public page reloads for a visitor. Before, the lifetime set by
  `Auth(session=)` was checked only when a page loaded or a socket
  connected, so a tab left open kept working past it until its
  connection dropped.
- `Auth(on_logout=)` decides where a person goes when they sign out or
  their sign-in expires under an open tab. The hook gets the `User` and
  returns a path on the app or a URL, and `None` keeps the login page.
  Before, sign-out always landed on the login page.
- The sign-out route answers the app's own pages only. Before, it
  answered a request from any site.
- The login page can be laid out by the app. `Auth(login=)` takes
  components, with a `ui.SignIn(provider_id)` where each way in goes, so
  a heading, a note or a line with "or" sits wherever it is wanted, and
  the ways in come in the app's order. Left alone, the page now draws a
  line between the provider buttons and the password form, whose word is
  the new interface string `or`, for a theme that sets its own strings.
  `ui.SignIn` works on a public page too.
- The Microsoft and Google buttons show their brand's mark.
  `auth.OAuth(icon=)` takes `microsoft`, `google`, the path of an image
  under `public/`, or an icon name, and an icon the bundle does not have
  is now refused when the app starts.
- A link is underlined, faintly, and the line firms up under the pointer.
  Under the default theme the primary color is the color of the text, so
  a link in Markdown, a `ui.Link`, a link cell in a table and a file
  card's link looked like the words around them. Links in a sidebar and
  in the header stay plain.
- A card's footer sits at the bottom of the card. In a grid, a card with
  less in it than its neighbor left its footer floating under the content
  with empty card below it.

## 0.1.7

- A theme's `font-sans` and `font-heading` tokens had no effect. The
  stylesheet carried the default font as a fixed value where it should
  have read the token, so only `font-mono` could be set. Both are read
  now, and `font-heading` is the font of headings and of the titles of
  cards, dialogs, sheets and the header.
- A dialog is never taller than the window, and its body scrolls when
  what it holds is taller or wider. Before, a wide table or a long line
  ran out of the side of the dialog, and tall content ran off the screen
  with no way to reach it. A sheet wraps a long word the same way.
- Large tables are quick to change. A render used to convert every cell
  of every table on the page one by one, 250 ms for ten thousand rows on
  each click anywhere on the page, and that is now one pass of about
  35 ms. A change sent the whole table again, and now sends the
  rows that changed. The tab drew every row again, and now draws the ones
  that changed. A table longer than two hundred rows draws the rows in
  view, so ten thousand rows open in under a second where they took
  eight.
- A table's header stays at the top of the table's own box, the one
  `height` gives it. `sticky_header` never took effect before.
  `ui.Column(wrap=True)` wraps, which it did not, and a row may be a
  dataclass, as the manual already said.
- A page's `close` hook is no longer cut off at its first `await` when a
  handler or a task ends its own session with `s.end()`. When the server
  stops, pages close before the `on_shutdown` hooks run, so a close hook
  still has the database those hooks close. In a strict test, a close
  hook that raises fails the test.
- `Session.close()` is gone from the public surface. Called from a
  handler it ended the session without telling the tab, which then sat
  there doing nothing. `s.end(message)` is the way to end a session, and
  the manual now says plainly that a closed tab ends its session after
  the grace period, not at once.
- The wire protocol is version 4, for the op that carries the changed
  items of a list. A tab left open across the upgrade reloads itself.
- `ui.Grid(cols={...})` takes `xl` next to `sm`, `md` and `lg`, refuses a
  width it does not know where it dropped one in silence, and draws any
  count from 1 to 12, where a count without a class of its own fell back
  to two columns. `sm` is the count on the narrowest screens, as before,
  and the manual now says so.
- `ui.Sheet` has a `size`, on the Dialog's scale. A width given through
  `cls` lost to the sheet's own.
- A chat command is a message without any text, so a command that takes
  no words can be sent from its chip. The message shows the command it
  was sent under. In a test, `page.send(chat, command="...")`.
- The reference says what a table's `tones` functions are called with and
  what `page.stream` holds, and the manual puts the five series limit next
  to `by`.
- Working on millwork needs uv 0.12.6 or newer. An older uv could not
  install the project under its own `no-build` setting, and is now told to
  update. Installing millwork from PyPI is not affected.

## 0.1.6

- The typed signatures a checker sees lost every positional parameter the
  runtime takes, so `ui.Form(Model)` and `ui.BarChart(rows)` failed to
  type-check, and `ui.Select(options=["a"])` was refused since the stub
  named what the field holds, not what the call accepts. The generator now
  finds the runtime's `__init__` where it lives and the one a chart
  inherits, and says what a validator accepts.
- `ui.Text` refuses a `variant`, `tone` or `align` it does not have, as
  Badge and Button already did; before, an unknown one rendered as body
  text.
- A destructive menu item no longer asks before its handler runs. Whether
  an action can be undone is the app's knowledge, so `confirm="..."` is
  what asks, in the dialog's destructive style when the item is
  destructive. The same holds for a table's row actions and a file card's
  actions.
- `ui.Link(active=True)` marks the link to the page the session is on, as
  `aria-current="page"`, and the manual's sidebar uses it.
- The reference says what each handler's payload is, and has sections on
  tasks and `mw.progress()`, forms and `ui.FormIssues`, path parameters
  and `mw.NotFound`, and `TestApp`. Session, task, app and harness methods
  that had no docstring have one.
- In a test, `page.click` on a `Download` starts the download, and
  `page.text()` leaves out props that pick from a fixed set, a variant or
  an alignment, so a check for a word on the page is not fooled by one.

## 0.1.5

- Dependencies wait two weeks. uv and pnpm resolve only versions that have
  been on their index for fourteen days, Dependabot proposes a bump on the
  same schedule, and a Python dependency is installed from a wheel, never
  built from a source distribution.
- The bundle's type check in CI checked nothing, since it ran against the
  solution-style tsconfig; it now runs the build's check.
- The State chapter says a session is one tab, shows a task that follows
  changes made elsewhere, and the reference describes the session's state
  as kept across pages.
- `TestApp`'s `settle()` no longer waits for a quiet task, the kind that
  waits for a change made elsewhere, and gives up after ten seconds
  naming what still runs instead of after a hundred. `page.toast_action
  ("Undo")` presses a toast's button.
- A table cell's tone colors the cell for every format, and a badge wears
  `success` and `warning` in color. Before, a cell tone reached only
  badges, as an outline.
- `ui.Header` is in the reference, and its links reach a narrow screen
  through the menu.
- `ui.Progress(task=)` shows a canceled task as canceled instead of
  freezing at its last value.
- `--debug` no longer turns on uvicorn's frame-level log, which buried
  millwork's own warnings, and reaches the server `--reload` starts, which
  had no log of its own before.
- A task that fails and that no handler awaits is reported like a handler
  that raised, so a strict `TestApp` raises it in the test.
- The "changed nothing" warning says what it checks: nothing the page
  shows changed.

## 0.1.4

- One state per session. The app declares the model, `s.state` is the
  session's instance of it, and it stays as the tab moves between pages,
  so a value one page set is there for the next. `@app.page(state=)` is
  gone, and a page's `close` hook runs when the session leaves the page
  as well as when it ends. The State chapter shows how a bigger app
  splits the model into a slice per feature, and how a page renders
  components it cannot count.
- The manual's examples read `s.state.<model>` as an app would. The
  manual composes its state from the models the examples define.
- An unknown icon name fails in Python, with the closest names in the
  error, instead of a warning in the browser console. The set is
  `mw.ICONS`.
- `ui.Page(title=)` names the browser tab, and a title that changes
  between renders follows.
- `ui.NumberInput` reports on Enter as the manual said.
- A `ui.MenuItem` asks before a destructive action wherever it is, in a
  `DropdownMenu` too, and `confirm="..."` gives it the question's words.
- A form opens with the value a field's `default_factory` makes.
- A state model may hold a task as `mw.Task | None`.
- `page.find("key")` in a test finds a keyed component in a slot such as a
  card's footer.
- The built-in not-found page draws its home icon again.
- Every component carries a typed signature for mypy and pyright, so
  positional children pass and a wrong prop or value shows in the editor.
- `TestApp` raises in the test what a page function, handler or hook
  raised, with a note saying where; `strict=False` keeps the old way.
- A handler that cannot take `(session, payload)` is refused when the page
  is built, with the expected shape in the error.
- `ui.Page` lays its children out with a `gap`, six by default.
- `Theme(currency=)` names the currency the `currency` format uses, and
  number and date formats follow the theme's locale as the manual said.
- `millwork reference` prints the catalog as a Markdown lookup table, and
  the manual serves it at `/llms.txt`.
- A chart's `colors={"name": slot}` fixes a series, or a pie's slice, to
  one of the five chart colors, so two charts over the same categories
  agree. A named slot stays reserved while its series is filtered away,
  and the rest take the free slots in order.
- The README has a whole page, the manual lists the form widgets, says
  where an upload's bytes are, and that a `Stat` is a card of its own.

## 0.1.3

- A `ui.Progress` draws one bar again. The progress primitive had started
  drawing a second track of its own.
- The hosted manual is deployed from the release's own wheel, so a deploy
  no longer waits on PyPI's index.
- A security policy, in `SECURITY.md`.
- `ui.PieChart`, one slice per row, with the smallest folding into one
  gray slice past five, a donut with a figure in the middle, share labels
  and a click per slice.

## 0.1.2

- Fix the automatic docs release.
- Improve docs prose and sentences.

## 0.1.1

- What can be pressed shows it: buttons, toggles, table rows, file cards
  and badges take the theme's `accent` tint under the pointer, buttons get
  the pointer cursor and a pressed shade, and a toggle that is on carries
  the primary color. Under a theme whose `muted` is close to white, the
  composer's buttons and command chips had shown nothing.
- The manual is hosted at millwork-ui.com, deployed from PyPI by each
  release; its examples take uploads under a small quota.
- Bundle packages updated: cn 0.5, lucide-react 1.59, React 19.3.1,
  recharts 3.10.1.

## 0.1.0

The first release on PyPI.

- A catalog of components on shadcn/ui: layout, text, inputs, feedback,
  tables, charts, forms from Pydantic models, files, tasks with progress,
  and a chat surface that streams replies from Python.
- One model of state: Python owns it, a page is a function of it, and the
  browser receives patches.
- Files, uploads and downloads over the session's socket, so replicas need
  no sticky routing and no shared storage.
- Sign-in with password, OAuth and proxy-header providers behind one
  `on_login` hook; a theme file in the shadcn token vocabulary.
- A test harness that drives a page without a browser.
- `millwork run` serves an app on a port or a unix socket, behind a proxy
  and under a path prefix; `millwork docs` serves the manual, whose every
  example runs.
