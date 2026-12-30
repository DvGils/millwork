"""Fields and forms in a real browser: what a person fills in, and what the
model holds of it that they cannot see."""

import asyncio
import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Annotated, Any, Literal

from browser import Page, holds, needs_a_browser, turns
from pydantic import BaseModel, Field, SecretStr

import millwork as mw
from millwork import ui
from millwork.theme import Theme

pytestmark = needs_a_browser


class OneForm:
    """An app with one form, and what its handler was given."""

    def __init__(self, form: Callable[..., ui.Form]) -> None:
        self.app = mw.App("form", public=None, components=None)
        self.got: list[Any] = []

        @self.app.page("/")
        def home(s: mw.Session) -> ui.Component:
            return ui.Page(form(on_submit=lambda s, value: self.got.append(value)))

    async def save(self, page: Page) -> Any:
        count = len(self.got)
        await page.read("document.querySelector('form').requestSubmit()")
        for _ in range(100):
            if len(self.got) > count:
                return self.got[-1]
            await asyncio.sleep(0.02)
        return await page.read("document.querySelector('form').innerText")


def at(pointer: str, inside: str = "input") -> str:
    return f"document.querySelector({json.dumps(f'[data-field="{pointer}"] {inside}')})"


async def fill(page: Page, pointer: str, text: str) -> None:
    """Put a text in a field in place of what it holds."""
    await page.read(f"void ({at(pointer)}.focus(), {at(pointer)}.select())")
    if text:
        await page.tab.call("Input.insertText", text=text)
    else:
        await page.key("Backspace", 8)


async def test_a_model_in_a_form_shows_what_is_saved() -> None:
    class Address(BaseModel):
        street: str = ""
        invoices: bool = True
        country: str = "NL"

    class Person(BaseModel):
        address: Address | None = None
        homes: list[Address] = []

    one = OneForm(lambda **on: ui.Form(Person, initial={"homes": [{"street": "Kade 1"}]}, **on))
    async with Page(one.app) as page:
        for place in ("/address", "/homes/0"):
            assert (
                await page.read(at(f"{place}/invoices", "[role=switch]") + ".ariaChecked") == "true"
            )
            assert await page.read(at(f"{place}/country") + ".value") == "NL"
        # One that is none stays none until something is filled in.
        saved = await one.save(page)
        assert saved.address is None and saved.homes[0].invoices is True
        await fill(page, "/address/street", "Dam 2")
        assert (await one.save(page)).address == Address(street="Dam 2")


async def test_a_union_is_known_by_every_tag_it_has() -> None:
    class First(BaseModel):
        version: Literal[1] = 1
        name: str = ""

    class Second(BaseModel):
        version: Literal[2, 3] = 2
        title: str = ""

    class File(BaseModel):
        of: Annotated[First | Second, Field(discriminator="version")]
        maybe: Annotated[First | Second, Field(discriminator="version")] | None = None

    one = OneForm(lambda **on: ui.Form(File, initial={"of": {"version": 3, "title": "a"}}, **on))
    async with Page(one.app) as page:
        await fill(page, "/of/title", "b")
        # One that may be none shows no fields of a type nobody has chosen.
        assert await page.read(at("/maybe/name") + " === null") is True
        saved = await one.save(page)
        assert saved == File(of=Second(version=3, title="b"))


async def test_what_a_form_does_not_show_as_it_is_stays_as_it_is() -> None:
    class Settings(BaseModel):
        host: str = ""
        api_key: SecretStr = SecretStr("")

    held = Settings(host="a", api_key=SecretStr("sk-real"))
    one = OneForm(lambda **on: ui.Form(Settings, initial=held, **on))
    async with Page(one.app) as page:
        await fill(page, "/host", "b")
        saved = await one.save(page)
        assert (saved.host, saved.api_key.get_secret_value()) == ("b", "sk-real")
        await fill(page, "/api_key", "sk-new")
        assert (await one.save(page)).api_key.get_secret_value() == "sk-new"


async def test_an_optional_field_is_emptied_and_keeps_its_limits() -> None:
    class Order(BaseModel):
        discount: Decimal | None
        kind: Literal["admin"] | None = None
        code: str = Field("x", json_schema_extra={"widget": "password"})

    held = {"discount": "5.00", "code": "old"}
    one = OneForm(lambda **on: ui.Form(Order, initial=held, **on))
    async with Page(one.app) as page:
        assert "*" not in await page.read("document.querySelector('form').innerText")
        await fill(page, "/discount", "")
        await fill(page, "/code", "")
        assert await one.save(page) == Order(discount=None, kind=None, code="")


async def test_a_number_is_the_servers_to_refuse() -> None:
    class Order(BaseModel):
        pieces: int = Field(5, ge=1, multiple_of=5)
        boxes: int = 1
        note: str = ""

    # One from before there was a limit can still be saved.
    held = {"pieces": 5, "boxes": 50}
    limits = {"/boxes": {"max": 10}}
    one = OneForm(lambda **on: ui.Form(Order, initial=held, overrides=limits, **on))
    async with Page(one.app) as page:
        await fill(page, "/note", "x")
        assert await one.save(page) == Order(pieces=5, boxes=50, note="x")
        await page.read(f"{at('/pieces')}.focus()")
        await page.key("ArrowUp", 38)
        assert (await one.save(page)).pieces == 10
        await fill(page, "/boxes", "60")
        assert "10" in await one.save(page)


async def test_a_moment_stays_in_its_time_zone() -> None:
    class Meeting(BaseModel):
        at: dt.datetime

    zone = dt.timezone(dt.timedelta(hours=2))
    held = Meeting(at=dt.datetime(2026, 3, 4, 10, 30, tzinfo=zone))
    one = OneForm(lambda **on: ui.Form(Meeting, initial=held, **on))
    async with Page(one.app) as page:
        await page.read(
            "(() => { const i = document.querySelector('form input[type=time]');"
            " Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')"
            ".set.call(i, '11:30');"
            " i.dispatchEvent(new Event('input', { bubbles: true })); })()"
        )
        assert (await one.save(page)).at == dt.datetime(2026, 3, 4, 11, 30, tzinfo=zone)


async def test_ticks_that_follow_quickly_all_count() -> None:
    app = mw.App("ticks", public=None, components=None)
    held: dict[str, list[str]] = {"boxes": [], "buttons": [], "chips": [], "rows": []}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def keep(name: str) -> Any:
            async def kept(s: mw.Session, value: list[str]) -> None:
                await asyncio.sleep(0.3)
                held[name] = value

            return kept

        woods = ["Ash", "Oak", "Elm"]
        return ui.Page(
            ui.CheckboxGroup(
                options=woods, value=held["boxes"], on_change=keep("boxes"), key="boxes"
            ),
            ui.ToggleGroup(
                options=woods,
                value=held["buttons"],
                multiple=True,
                on_change=keep("buttons"),
                key="buttons",
            ),
            ui.Table(
                rows=[{"id": w} for w in woods],
                selection="rows",
                selected=held["rows"],
                on_select=keep("rows"),
                key="rows",
            ),
            ui.MultiSelect(
                options=woods, value=held["chips"], on_change=keep("chips"), key="chips"
            ),
        )

    places = {
        "boxes": "[role=checkbox]",
        "buttons": "button",
        "rows": "tbody [role=checkbox]",
        "chips": None,
    }
    async with Page(app) as page:
        for name, place in places.items():
            if place is None:
                await page.click('[data-node$="/chips"] input', at_most=400)
            within = f'[data-node$="/{name}"] {place}' if place else "[role=option]"
            for n in (0, 1):
                await page.read(f"document.querySelectorAll({json.dumps(within)})[{n}].click()")
                await asyncio.sleep(0.05)
            for _ in range(100):
                if held[name] == ["Ash", "Oak"]:
                    break
                await asyncio.sleep(0.02)
            assert held[name] == ["Ash", "Oak"], name


async def test_a_press_on_the_chosen_day_is_a_yes_to_it() -> None:
    app = mw.App("day", public=None, components=None)
    said: list[Any] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.DatePicker(value="2026-03-04", on_change=lambda s, day: said.append(day), key="day")
        )

    async with Page(app) as page:
        await page.click('[data-node$="/day"] button', at_most=400)
        await page.read("document.querySelector('[role=grid] [aria-selected=true] button').click()")
        assert await turns(page, "!document.querySelector('[role=grid]')")
        assert said in ([], ["2026-03-04"])
        assert "4" in await page.read("document.querySelector('[data-node$=\"/day\"]').innerText")


async def test_a_number_is_typed_the_way_the_app_writes_one() -> None:
    class Reading(BaseModel):
        amount: float = 0
        cost: Decimal | None = None

    # The browser is an English one, and the app is not.
    app = mw.App("nl", public=None, components=None, theme=Theme(locale="nl"))
    got: list[Any] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(Reading, on_submit=lambda s, v: got.append(v)),
            ui.NumberInput(key="own", max=30, step=0.5, on_change=lambda s, v: got.append(v)),
        )

    own = "document.querySelector('[data-node$=\"/own\"] input')"
    async with Page(app) as page:
        await fill(page, "/amount", "1.234,5")
        await fill(page, "/cost", "12,50")
        await page.read("document.querySelector('form').requestSubmit()")
        assert await holds(lambda: got)
        assert got == [Reading(amount=1234.5, cost=Decimal("12.50"))]
        assert str(got[0].cost) == "12.50"
        got.clear()
        await page.read(f"void {own}.focus()")
        await page.tab.call("Input.insertText", text="1x5")
        await page.key("Enter", 13)
        # Nothing that is typed is left out, or it would be another number.
        assert await page.read(f"[{own}.value, {own}.ariaInvalid]") == ["1x5", "true"]
        assert got == []
        await page.read(f"void {own}.select()")
        await page.tab.call("Input.insertText", text="\u20ac 12,5")
        await page.key("ArrowUp", 38)
        assert await page.read(f"{own}.value") == "13"
        await page.key("ArrowDown", 40)
        await page.key("ArrowDown", 40)
        assert await page.read(f"{own}.value") == "12"
        await page.read(f"void {own}.select()")
        await page.tab.call("Input.insertText", text="1.2.3")
        await page.key("Enter", 13)
        # No number is not nothing, and says so.
        assert await page.read(f"{own}.ariaInvalid") == "true" and got == []
        await page.read(f"void {own}.select()")
        await page.tab.call("Input.insertText", text="7,25")
        await page.key("Enter", 13)
        await page.rest()
        assert got == [7.25]


async def test_what_someone_types_is_not_changed_under_their_hands() -> None:
    app = mw.App("two", public=None, components=None)
    changed = mw.Signal()
    held: dict[str, Any] = {"text": "ten", "number": 10}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def store(name: str) -> Any:
            return lambda s, value: held.update({name: value})

        def send(s: mw.Session, value: str) -> None:
            held["text"] = ""

        return ui.Page(
            ui.Input(value=held["text"], key="t", on_change=store("text"), on_submit=send),
            ui.NumberInput(value=held["number"], key="n", on_change=store("number")),
        )

    home.connect(lambda s: s.follow(changed))

    def field(key: str) -> str:
        find = f'[data-node$="/{key}"]'
        return f"document.querySelector('{find} input, input{find}')"

    async with Page(app) as page:
        for key, first, name, other, more, whole in (
            ("t", "twen", "text", "nine", "ty", "twenty"),
            ("n", "2", "number", 9, "1", 21),
        ):
            await page.read(f"void ({field(key)}.focus(), {field(key)}.select())")
            await page.tab.call("Input.insertText", text=first)
            await asyncio.sleep(0.5)
            held[name] = other
            changed.fire()
            await page.rest()
            await page.tab.call("Input.insertText", text=more)
            assert await page.read(f"{field(key)}.value") == f"{first}{more}"
            await page.read("document.activeElement.blur()")
            for _ in range(100):
                if held[name] == whole:
                    break
                await asyncio.sleep(0.02)
            assert held[name] == whole
        # Someone who only looked at it sees what there is.
        await page.read(f"void {field('t')}.focus()")
        held["text"] = "nine"
        changed.fire()
        assert await turns(page, f"{field('t')}.value === 'nine'")
        # What a handler makes of a text that was sent off shows at once.
        await page.tab.call("Input.insertText", text=" lives")
        await page.key("Enter", 13)
        assert await turns(page, f"{field('t')}.value === ''")


async def test_a_new_range_begins_at_any_day() -> None:
    app = mw.App("range", public=None, components=None)
    got: list[Any] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        june = (dt.date(2026, 6, 1), dt.date(2026, 6, 30))
        return ui.Page(
            ui.DatePicker(range=True, default=june, on_change=lambda s, v: got.append(v))
        )

    async def day(n: int) -> None:
        await page.read(
            f"[...document.querySelectorAll('[role=gridcell] button')]"
            f".find((b) => b.textContent.trim() === '{n}').click()"
        )
        await page.rest()

    is_open = "!!document.querySelector('[role=grid]')"
    async with Page(app) as page:
        for days, comes_to in (((20, 10), (10, 20)), ((15, 15), (15, 15))):
            await page.click("main button, [data-slot=popover-trigger]")
            assert await turns(page, is_open)
            await day(days[0])
            assert await page.read(is_open)
            await day(days[1])
            assert await turns(page, f"!{is_open}")
            assert [str(d)[-2:] for d in got.pop()] == [f"{n}" for n in comes_to] and not got


async def test_a_change_counts_that_comes_before_the_next_drawing() -> None:
    class Line(BaseModel):
        name: str = ""

    class Order(BaseModel):
        lines: list[Line] = []

    one = OneForm(lambda **on: ui.Form(Order, **on))
    async with Page(one.app) as page:
        # Two presses in one go, on the buttons as they were drawn before
        # them, which is what a browser does with them that has much to do.
        twice = (
            "void ((b) => {{ b.click(); b.click(); }})("
            "[...document.querySelectorAll('form button')].find((b) => {}))"
        )
        await page.read(twice.format("/^add/i.test(b.textContent)"))
        await page.read(twice.format("/^add/i.test(b.textContent)"))
        await page.rest()
        assert len((await one.save(page)).lines) == 4
        # The second press is on a row that has gone by then.
        await page.read(twice.format("b.ariaLabel === 'Remove'"))
        await page.rest()
        assert len((await one.save(page)).lines) == 3


async def test_who_types_without_a_pause_is_heard() -> None:
    app = mw.App("typing", public=None, components=None)
    heard: list[str] = []
    app.page("/")(lambda s: ui.Page(ui.Input(key="t", on_change=lambda s, v: heard.append(v))))
    async with Page(app) as page:
        await page.read("void document.querySelector('input').focus()")
        for _ in range(30):
            await page.tab.call("Input.insertText", text="a")
            await asyncio.sleep(0.06)
        # Long before the typing stopped, and not for every letter.
        assert 1 <= len(heard) <= 4
        await page.tab.call("Input.insertText", text="b")
        await page.read("void window.dispatchEvent(new Event('pagehide'))")
        await asyncio.sleep(0.1)
        assert heard[-1] == "a" * 30 + "b"


async def test_a_text_takes_the_place_of_the_choice_there_was() -> None:
    app = mw.App("combo", public=None, components=None)
    got: list[Any] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        options = ["Beans", "Peas"]
        return ui.Page(
            ui.Combobox(
                options=options,
                default="Beans",
                allow_custom=True,
                on_change=lambda s, v: got.append(v),
            )
        )

    async with Page(app) as page:
        await page.click("input")
        await asyncio.sleep(0.1)
        await page.tab.call("Input.insertText", text="Leeks")
        await page.key("Tab", 9)
        await page.rest()
        assert got == ["Leeks"]


async def test_back_takes_a_search_field_along() -> None:
    app = mw.App("search", public=None, components=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        q = s.query.get("q", "")
        return ui.Page(
            ui.Input(value=q, key="q", on_change=lambda s, v: s.navigate(f"/?q={v}")),
            ui.Text(f"Results for {q}."),
        )

    async with Page(app) as page:
        await page.read("void document.querySelector('input').focus()")
        for text, whole in (("rosa", "rosa"), ("x", "rosax")):
            await page.tab.call("Input.insertText", text=text)
            assert await turns(page, f"document.body.innerText.includes('Results for {whole}.')")
        await page.read("history.back()")
        assert await turns(page, "document.body.innerText.includes('Results for rosa.')")
        assert await turns(page, "document.querySelector('input').value === 'rosa'")


async def test_words_stay_apart_where_the_handler_takes_the_spaces_off() -> None:
    app = mw.App("tidy", public=None, components=None)
    held = {"text": ""}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def keep(s: mw.Session, text: str) -> None:
            held["text"] = text.strip()

        return ui.Page(ui.Input(value=held["text"], key="t", on_change=keep))

    async with Page(app) as page:
        await page.read("void document.querySelector('input').focus()")
        for word in ("Who ", "are ", "they "):
            await page.tab.call("Input.insertText", text=word)
            await asyncio.sleep(0.4)
        assert held["text"] == "Who are they"
        await page.read("void document.activeElement.blur()")
        assert await turns(page, "document.querySelector('input').value === 'Who are they'")
