// What a text field shows when the server owns its value, next to what the
// person in it is typing. The server's value is what counts, and it can be
// another one than what was typed: a handler takes a space off it, or empties
// the field. It can also be someone else's, and that one waits for as long as
// a person is writing in the field, so that typing is never undone halfway.

// How long an answer is waited for, in milliseconds.
export const ANSWERED_WITHIN = 3000;

export class OwnedText {
  // The server's value, and whether it was kept from the screen.
  held: string;
  private owed = false;
  // It is a text of the person's own from before the last one, and either on
  // its way still or what the server made of the last one. The answer to that
  // one tells.
  private older = false;
  // The keyboard is in the field, and something was typed since it came or
  // since the text was sent off.
  private inside = false;
  private writing = false;
  // What was typed is about to be told, once the typing has stopped for a
  // moment. The keyboard can have left the field by then.
  private due = false;
  // What the server held when the person began on the text that is there now.
  private before: string | null = null;
  // The changes made by hand, counted: how many there were, up to which one
  // the server was told, up to which one it has had its say, and up to which
  // one the field went by that.
  private typed = 0;
  private said = 0;
  private judged = 0;
  private settled = 0;
  // What the server was told and has not answered yet, oldest first.
  private told: { text: string; mine: number }[] = [];
  private last: { mine: number; through: boolean } | null = null;
  // The texts this tab has told, the last few of them.
  private wrote: string[] = [];
  // How often the server's value took the place of what was there. What is
  // typed in between is one text, of which the last is all.
  run = 0;
  // Its own among the fields of a tab: the same page a second time has a
  // field by the same name.
  readonly name = Math.random().toString(36).slice(2);
  private handed = 0;

  constructor(value: string) {
    this.held = value;
  }

  // Whether something was typed that the server was not told.
  get unsaid(): boolean {
    return this.typed !== this.said;
  }

  types(due = false) {
    this.before ??= this.held;
    this.typed += 1;
    this.writing = true;
    this.due = due;
  }

  // The server is told this text. Answers which change that was, to say so
  // when it is answered.
  says(text: string): number {
    this.said = this.typed;
    this.owed = false;
    this.due = false;
    this.told.push({ text, mine: this.typed });
    this.wrote = [...this.wrote.slice(-49), text];
    this.last = { mine: this.typed, through: false };
    return this.typed;
  }

  // The field holds again what the server was told last, so there is nothing
  // to tell: the word on that goes for this change too.
  repeats() {
    this.said = this.typed;
    if (!this.last) return;
    this.last.mine = this.typed;
    if (this.last.through) this.judged = Math.max(this.judged, this.typed);
  }

  // The text went off as a whole, with Enter say. What the server makes of
  // the field after that is not in the way of any typing.
  // `whole` when it was sent as an entry, and is not the tab's alone any more.
  sent(whole = false) {
    this.writing = false;
    if (whole) this.handed = this.typed;
  }

  // Whether there is a text in it that was typed and not sent as an entry.
  get kept(): boolean {
    return this.before !== null && this.typed > this.handed;
  }

  // Another value of the server's. Whether the field shows it.
  hears(value: string): boolean {
    if (value === this.held) return false;
    this.held = value;
    this.older = false;
    const at = this.told.map((t) => t.text).lastIndexOf(value);
    if (at >= 0) {
      // What was typed a moment ago, on its way back. There can be more in
      // the field by now.
      this.told = this.told.slice(at + 1);
      return false;
    }
    // One from before the last can be long on its way, longer than an answer is
    // waited for.
    const last = this.told.at(-1)?.text;
    if (last !== undefined && this.isOwn(value) && last.trim() !== value.trim()) {
      this.older = true;
      return false;
    }
    // A handler that takes the space off its end would join the next word to
    // this one. It shows once the person is done.
    const answers = this.told.length > 0 && !this.unsaid && !(this.writing && last !== value && last?.trim() === value.trim());
    if (this.due || (this.inside && this.writing && !answers)) {
      this.owed = true;
      return false;
    }
    // What the server made of the text is the person's still. Another one's
    // is not.
    if (!answers) this.before = null;
    this.takes();
    return true;
  }

  // The server is done with a change. `through` says whether the page as it
  // is now is its last word: it is not when the handler raised, or left the
  // storing to work that still runs. The text stays then, so that it is never
  // lost to a mishap. Answers whether the field goes by the server's value.
  // With no last word, on one that was never sent say, the ones before it can
  // still be on their way back. It is null for no answer at all. After any
  // answer an earlier text is not on its way any more, and is the server's.
  answered(mine: number, through: boolean | null): boolean {
    this.told = this.told.filter((t) => (through ? t.mine > mine : t.mine !== mine));
    if (this.last && this.last.mine >= mine && !this.told.length) this.last.through = Boolean(through);
    if (through || (this.older && through !== null)) this.judged = Math.max(this.judged, mine);
    else if (this.older) {
      this.older = false;
      this.owed = true;
    }
    return this.settles();
  }

  // Whether this is a text the tab told before: what is stored is the
  // person's own then, and nobody else has changed it.
  isOwn(value: string): boolean {
    return value !== "" && this.wrote.includes(value);
  }

  // Another session has the page and holds this `value`, while `text` is what
  // stands in the field. It can have been told something already, as its page
  // was still to come. Nothing is told to it: what the one before heard can
  // be stored, and this one can be on another record. So the field shows the
  // value, at once or when the person who types in it is done. `gone` says
  // that a text the person typed is not in it then. A field that keeps its
  // own text, `keeps`, goes on with it unless its default has changed.
  startsAnew(value: string, text: string, keeps: boolean): { take: boolean; gone: boolean } {
    const began = this.before;
    this.held = value;
    if (began === null || value === text) {
      this.takes();
      if (value !== text) this.before = null;
      return { take: value !== text, gone: false };
    }
    if (this.due || (this.inside && this.unsaid)) return { take: false, gone: false };
    if (keeps && (value === began || this.isOwn(value))) return { take: false, gone: false };
    if (!keeps && this.inside && this.writing) {
      this.owed = true;
      return { take: false, gone: true };
    }
    this.before = null;
    this.takes();
    return { take: true, gone: true };
  }

  // Whether what stands in the field was typed there.
  get byHand(): boolean {
    return this.before !== null;
  }

  enters() {
    // Not for a window that comes back with the keyboard still in the field.
    if (!this.inside) this.writing = false;
    this.inside = true;
  }

  // The keyboard leaves. A window that loses it leaves it in the field, for
  // when the person comes back.
  leaves(stillIn: boolean): boolean {
    this.inside = stillIn;
    return this.settles();
  }

  private settles(): boolean {
    if ((this.inside && !this.older) || this.told.length || this.unsaid) return false;
    if (!this.owed && (this.judged !== this.typed || this.settled === this.typed)) return false;
    if (this.owed && this.wrote.at(-1)?.trim() !== this.held.trim()) this.before = null;
    this.takes();
    return true;
  }

  private takes() {
    this.run += 1;
    this.told = [];
    this.owed = false;
    this.older = false;
    this.due = false;
    this.writing = false;
    this.said = this.typed;
    this.settled = this.typed;
  }
}
