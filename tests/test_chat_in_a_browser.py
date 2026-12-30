"""A chat in a real browser: what the reader sees of a reply, and what is left
of it afterwards."""

import asyncio
from typing import Any

import pytest
from browser import Page, needs_a_browser, turns

import millwork as mw
from millwork import ui

pytestmark = needs_a_browser

TEXT = "document.body.innerText"


def a_chat(**props: Any) -> mw.App:
    app = mw.App("chat", public=None, components=None)
    offers: list[str] = []

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            match turn.text:
                case "limit":
                    await reply.error("You have used your questions of today.")
                case "picture":
                    call = await reply.tool("look", {})
                    await call.output([{"id": 1, "thumb": b"\xff\xd8"}])
                    await reply.text("Seen \ud83d.")
                case "offer":
                    # The first time there is more to ask, and then no more.
                    offers.append("Tell me more")
                    await reply.text(f"Answer {len(offers)}.")
                    if len(offers) == 1:
                        await reply.suggestions(offers)
                case "steps":
                    await reply.text(
                        "1. Install\n\n```\na\n```\n\n2. Run\n\n```\nb\n```\n\n3. Look"
                    )
                case said:
                    await reply.text(f"You said {said}.")

    def other(s: mw.Session, _: None) -> None:
        s.chat("chat").load(
            [mw.UIMessage(id="m", role="user", parts=[{"type": "text", "text": "Hi"}])]
        )

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Row(
                ui.Button("New chat", on_click=lambda s, _: s.chat("chat").clear()),
                ui.Button("Open another", on_click=other),
            ),
            ui.Chat(key="chat", on_message=answer, cls="h-96", **props),
        )

    return app


async def say(page: Page, text: str) -> None:
    await page.read("document.querySelector('textarea').focus()")
    await page.tab.call("Input.insertText", text=text)
    await page.read("document.querySelector('button[aria-label=Send]').click()")
    assert await turns(page, "!!document.querySelector('button[aria-label=Send]')")
    await page.rest()


@pytest.mark.parametrize("steps", ["collapsed", "hidden"])
async def test_what_the_app_has_to_say_is_not_folded_away(steps: str) -> None:
    async with Page(a_chat(show_steps=steps)) as page:
        await say(page, "limit")
        assert await turns(page, f"{TEXT}.includes('You have used your questions of today.')")


async def test_an_output_that_is_no_text_leaves_the_page_working() -> None:
    async with Page(a_chat()) as page:
        await say(page, "picture")
        assert await turns(page, f"{TEXT}.includes('Seen')")
        await say(page, "more")
        assert await turns(page, f"{TEXT}.includes('You said more.')")
        await page.go("/")
        assert await turns(page, f"{TEXT}.includes('You said more.')")


@pytest.mark.parametrize("then", ["New chat", "Open another", "Regenerate"])
async def test_what_a_reply_offered_goes_with_it(then: str) -> None:
    app = a_chat(suggestions=["What can you do?"])
    async with Page(app) as page:
        await say(page, "offer")
        assert await turns(page, f"{TEXT}.includes('Tell me more')")
        await page.press(then)
        if then == "Regenerate":
            assert await turns(page, f"{TEXT}.includes('Answer 2.')")
        assert await turns(page, f"!{TEXT}.includes('Tell me more')")
        assert ("What can you do?" in await page.read(TEXT)) is (then == "New chat")


async def test_a_list_goes_on_counting_after_what_is_between() -> None:
    async with Page(a_chat()) as page:
        await say(page, "steps")
        counted = "[...document.querySelectorAll('ol')].map((l) => l.start).join()"
        assert await turns(page, f"{counted} === '1,2,3'")


async def test_an_enter_that_ends_a_composed_word_sends_nothing() -> None:
    async with Page(a_chat()) as page:
        await page.read("document.querySelector('textarea').focus()")
        await page.tab.call(
            "Input.imeSetComposition", text="\u306b\u307b\u3093", selectionStart=3, selectionEnd=3
        )
        await page.tab.call(
            "Input.dispatchKeyEvent",
            type="rawKeyDown",
            key="Enter",
            code="Enter",
            windowsVirtualKeyCode=229,
        )
        await asyncio.sleep(0.4)
        assert "You said" not in await page.read(TEXT)


async def test_a_long_thread_keeps_up_with_a_reply() -> None:
    app = mw.App("long", public=None, components=None)
    text = "\n\n".join(
        f"**Part {n}** with `code` and a [link](/a).\n\n- one\n- two" for n in range(8)
    )

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            for n in range(100):
                await reply.text(f"w{n} ")
                await asyncio.sleep(0.01)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Chat(key="chat", on_message=answer, cls="h-96"))

    @home.connect
    def held(s: mw.Session) -> None:
        s.chat("chat").load(
            {
                "id": str(n),
                "role": "assistant" if n % 2 else "user",
                "parts": [{"type": "text", "text": text}],
            }
            for n in range(200)
        )

    async with Page(app) as page:
        await page.read(
            "(() => { window.blocked = 0; new PerformanceObserver((l) => l.getEntries()"
            ".forEach((e) => { window.blocked += e.duration; }))"
            ".observe({ entryTypes: ['longtask'] }); })()"
        )
        await say(page, "go")
        assert await turns(page, f"{TEXT}.includes('w99')", 10)
        # Reading every message again for each word takes many seconds.
        assert await page.read("window.blocked") < 1500


async def test_the_composer_fits_a_phone() -> None:
    app = mw.App("phone", public=None, components=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        commands = [ui.Command(id=w, label=w) for w in ("Weather", "Watering", "Harvest")]
        return ui.Page(
            ui.Chat(
                key="c",
                on_message=lambda s, turn: None,
                commands=commands,
                attachments=ui.Accept(accept=[".txt"]),
            )
        )

    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=390,
            height=780,
            deviceScaleFactor=1,
            mobile=True,
        )
        await page.rest()
        send = "document.querySelector('button[aria-label=Send]').getBoundingClientRect().right"
        assert await page.read(send) <= 390
        assert await page.read("document.documentElement.scrollWidth") <= 390


async def test_a_message_the_page_refuses_is_in_the_composer_again() -> None:
    app = mw.App("busy", public=None, components=None)
    done = asyncio.Event()

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
            async with turn.reply() as reply:
                await done.wait()
                await reply.text("Yes")

        return ui.Page(ui.Chat(key="c", on_message=answer))

    async with Page(app) as page:
        # The second one is sent before the tab knows of the reply.
        await page.read("void document.querySelector('textarea').focus()")
        await page.tab.call("Input.insertText", text="First")
        await page.key("Enter", 13)
        second = "{ text: 'Second', files: [], command: null }"
        await page.read(f"void window.__mwEmit('root/c', 'message', {second})")
        assert await turns(page, "document.querySelector('textarea').value === 'Second'")
        done.set()
