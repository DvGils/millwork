"""Fields and forms in a real browser: what a person fills in, and what the
model holds of it that they cannot see."""

import asyncio
import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Annotated, Any, Literal

from browser import Page, needs_a_browser, turns
from pydantic import BaseModel, Field, SecretStr

import millwork as mw
from millwork import ui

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
            "(() => { const i = document.querySelector('form input');"
            " Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')"
            ".set.call(i, '2026-03-04T11:30');"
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
