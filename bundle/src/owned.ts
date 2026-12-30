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
  // The keyboard is in the field, and something was typed since it came or
  // since the text was sent off.
  private inside = false;
  private writing = false;
  // What was typed is about to be told, once the typing has stopped for a
  // moment. The keyboard can have left the field by then.
  private due = false;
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

  constructor(value: string) {
    this.held = value;
  }

  // Whether something was typed that the server was not told.
  get unsaid(): boolean {
    return this.typed !== this.said;
  }

  types(due = false) {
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
  sent() {
    this.writing = false;
  }

  // Another value of the server's. Whether the field shows it.
  hears(value: string): boolean {
    if (value === this.held) return false;
    this.held = value;
    const at = this.told.map((t) => t.text).lastIndexOf(value);
    if (at >= 0) {
      // What was typed a moment ago, on its way back. There can be more in
      // the field by now.
      this.told = this.told.slice(at + 1);
      return false;
    }
    const answers = this.told.length > 0 && !this.unsaid;
    if (this.due || (this.inside && this.writing && !answers)) {
      this.owed = true;
      return false;
    }
    this.takes();
    return true;
  }

  // The server is done with a change. `through` says whether the page as it
  // is now is its last word: it is not when the handler raised, or left the
  // storing to work that still runs. The text stays then, so that it is never
  // lost to a mishap. Answers whether the field goes by the server's value.
  answered(mine: number, through: boolean): boolean {
    this.told = this.told.filter((t) => t.mine > mine);
    if (this.last && this.last.mine >= mine && !this.told.length) this.last.through = through;
    if (through) this.judged = Math.max(this.judged, mine);
    return this.settles();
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
    if (this.inside || this.told.length || this.unsaid) return false;
    if (!this.owed && (this.judged !== this.typed || this.settled === this.typed)) return false;
    this.takes();
    return true;
  }

  private takes() {
    this.told = [];
    this.owed = false;
    this.due = false;
    this.writing = false;
    this.said = this.typed;
    this.settled = this.typed;
  }
}
