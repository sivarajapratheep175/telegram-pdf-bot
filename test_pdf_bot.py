import asyncio
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image
from pypdf import PdfReader, PdfWriter

import pdf_bot


def make_pdf(page_count: int) -> bytes:
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=72, height=72)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class PageRangeTests(unittest.TestCase):
    def test_parses_inclusive_ranges_to_zero_based_indexes(self):
        self.assertEqual(pdf_bot.parse_page_range("1-3, 5", 5), [0, 1, 2, 4])

    def test_rejects_repeated_pages_and_out_of_bounds_ranges(self):
        for value in ("1-3,3", "0", "4-2", "1,6", ""):
            with self.subTest(value=value), self.assertRaises(pdf_bot.PageRangeError):
                pdf_bot.parse_page_range(value, 5)

    def test_sanitizes_user_supplied_pdf_names(self):
        self.assertEqual(pdf_bot.safe_stem(r"..\report/summary.pdf"), "_report_summary")
        self.assertEqual(pdf_bot.safe_stem(".pdf"), "")


class MenuTests(unittest.TestCase):
    def test_main_menu_has_only_phase_one_tools_in_requested_rows(self):
        expected = [
            ["menu:images"],
            ["menu:merge", "menu:split"],
            ["menu:language"],
        ]
        for language in ("en", "ta"):
            context = SimpleNamespace(user_data={"lang": language})
            keyboard = pdf_bot.main_menu_keyboard(context)
            actual = [
                [button.callback_data for button in row]
                for row in keyboard.inline_keyboard
            ]
            self.assertEqual(actual, expected)

    def test_merge_button_appears_only_after_two_pdfs(self):
        context = SimpleNamespace(user_data={"lang": "en"})
        for count, should_show in ((0, False), (1, False), (2, True)):
            session = pdf_bot.UserSession(
                "merge",
                "collect_pdfs",
                files=[
                    pdf_bot.StoredFile(f"{index}.pdf", b"pdf")
                    for index in range(count)
                ],
            )
            callbacks = {
                button.callback_data
                for row in pdf_bot.session_keyboard(context, session).inline_keyboard
                for button in row
            }
            self.assertEqual("flow:merge" in callbacks, should_show)

    def test_translation_keys_match_for_both_languages(self):
        self.assertEqual(set(pdf_bot.TEXTS["en"]), set(pdf_bot.TEXTS["ta"]))

    def test_image_collection_shows_count_create_remove_and_cancel(self):
        context = SimpleNamespace(user_data={"lang": "en"})
        session = pdf_bot.UserSession(
            "images",
            "collect_images",
            files=[
                pdf_bot.StoredFile("one.jpg", b"one"),
                pdf_bot.StoredFile("two.jpg", b"two"),
            ],
        )

        keyboard = pdf_bot.session_keyboard(context, session)
        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]

        self.assertIn("flow:images_done", callbacks)
        self.assertIn("flow:remove_last", callbacks)
        self.assertIn("nav:cancel", callbacks)
        self.assertIn("flow:back", callbacks)
        self.assertIn("2 image(s)", pdf_bot.session_prompt(context, session))


class PdfOperationsTests(unittest.TestCase):
    def test_image_conversion_produces_a_readable_single_page_pdf(self):
        source = BytesIO()
        Image.new("RGBA", (16, 16), (20, 40, 60, 128)).save(source, "PNG")
        jpeg = pdf_bot.to_jpeg(source.getvalue())
        pdf = pdf_bot.img2pdf.convert([jpeg])
        self.assertEqual(len(PdfReader(BytesIO(pdf)).pages), 1)

    def test_merge_and_split_preserve_requested_page_counts(self):
        first = make_pdf(2)
        second = make_pdf(1)
        merged = pdf_bot.merge_pdf_files([
            pdf_bot.StoredFile("first.pdf", first, 2),
            pdf_bot.StoredFile("second.pdf", second, 1),
        ])
        self.assertEqual(len(PdfReader(BytesIO(merged)).pages), 3)

        split = pdf_bot.split_pdf_pages(merged, [0, 2])
        self.assertEqual(len(PdfReader(BytesIO(split)).pages), 2)

    def test_encrypted_pdf_is_rejected_without_password_attempt(self):
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.encrypt("test-password")
        output = BytesIO()
        writer.write(output)
        with self.assertRaises(pdf_bot.PdfInputError) as raised:
            pdf_bot.open_pdf(output.getvalue())
        self.assertEqual(raised.exception.reason, "encrypted")


class SelfPingTests(unittest.IsolatedAsyncioTestCase):
    def test_self_ping_sends_a_head_request(self):
        with patch("pdf_bot.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value = SimpleNamespace(status=200)

            status = pdf_bot.send_self_ping("https://example.onrender.com/health")

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.onrender.com/health")
        self.assertEqual(request.get_method(), "HEAD")
        self.assertEqual(status, 200)

    async def test_self_ping_runs_the_request_off_the_event_loop(self):
        with (
            patch("pdf_bot.os.getenv", return_value="https://example.onrender.com/"),
            patch.object(pdf_bot.asyncio, "to_thread", new_callable=AsyncMock) as to_thread,
        ):
            to_thread.return_value = 200

            await pdf_bot.self_ping(SimpleNamespace())

        to_thread.assert_awaited_once_with(
            pdf_bot.send_self_ping,
            "https://example.onrender.com/health",
        )

    async def test_self_ping_logs_request_errors_without_raising(self):
        with (
            patch("pdf_bot.os.getenv", return_value="https://example.onrender.com"),
            patch.object(
                pdf_bot.asyncio,
                "to_thread",
                new_callable=AsyncMock,
                side_effect=TimeoutError,
            ),
            self.assertLogs(level="WARNING") as logs,
        ):
            await pdf_bot.self_ping(SimpleNamespace())

        self.assertIn("Self-ping failed (TimeoutError)", logs.output[0])


class SessionTests(unittest.TestCase):
    def tearDown(self):
        pdf_bot.SESSIONS.clear()

    def test_expiry_removes_only_the_expired_users_files(self):
        now = 100_000
        pdf_bot.SESSIONS[1] = pdf_bot.UserSession(
            "images",
            "collect_images",
            files=[pdf_bot.StoredFile("private.jpg", b"user one")],
            updated_at=now - pdf_bot.SESSION_RETENTION_SECONDS - 1,
        )
        pdf_bot.SESSIONS[2] = pdf_bot.UserSession(
            "images",
            "collect_images",
            files=[pdf_bot.StoredFile("private.jpg", b"user two")],
            updated_at=now,
        )

        self.assertEqual(pdf_bot.expire_sessions(now), 1)
        self.assertNotIn(1, pdf_bot.SESSIONS)
        self.assertEqual(pdf_bot.SESSIONS[2].files[0].data, b"user two")


class HandlerActionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pdf_bot.SESSIONS.clear()
        self.user_id = 123
        self.chat_id = 456
        self.query = SimpleNamespace(
            data="nav:cancel",
            answer=AsyncMock(),
        )
        self.update = SimpleNamespace(
            callback_query=self.query,
            effective_user=SimpleNamespace(id=self.user_id),
            effective_chat=SimpleNamespace(id=self.chat_id),
        )
        self.context = SimpleNamespace(
            user_data={},
            bot=SimpleNamespace(
                edit_message_text=AsyncMock(),
                send_message=AsyncMock(return_value=SimpleNamespace(message_id=99)),
                delete_message=AsyncMock(),
            ),
        )

    def tearDown(self):
        pdf_bot.SESSIONS.clear()

    async def test_nav_cancel_deletes_session(self):
        pdf_bot.SESSIONS[self.user_id] = pdf_bot.UserSession(
            "images",
            "collect_images",
            files=[pdf_bot.StoredFile("private.jpg", b"private image bytes")],
        )

        await pdf_bot.buttons(self.update, self.context)

        self.assertNotIn(self.user_id, pdf_bot.SESSIONS)
        self.context.bot.send_message.assert_awaited_once()

    async def test_status_is_replaced_at_bottom(self):
        self.context.user_data.update({
            pdf_bot.STATUS_MESSAGE_ID: 10,
            pdf_bot.STATUS_CHAT_ID: self.chat_id,
        })
        self.context.bot.send_message.side_effect = [
            SimpleNamespace(message_id=11),
            SimpleNamespace(message_id=12),
        ]

        await pdf_bot.show_status(self.update, self.context, "First status")
        await pdf_bot.show_status(self.update, self.context, "Second status")

        self.assertEqual(self.context.bot.send_message.await_count, 2)
        self.context.bot.delete_message.assert_any_await(
            chat_id=self.chat_id,
            message_id=10,
        )
        self.context.bot.delete_message.assert_any_await(
            chat_id=self.chat_id,
            message_id=11,
        )
        self.assertEqual(
            self.context.user_data[pdf_bot.STATUS_MESSAGE_ID],
            12,
        )

    async def test_back_on_empty_first_step_returns_home_and_ends_session(self):
        first_steps = (
            ("images", "collect_images"),
            ("merge", "collect_pdfs"),
            ("split", "split_upload"),
        )
        for action, stage in first_steps:
            with self.subTest(action=action):
                pdf_bot.SESSIONS[self.user_id] = pdf_bot.UserSession(action, stage)

                await pdf_bot.handle_back(self.update, self.context)

                self.assertNotIn(self.user_id, pdf_bot.SESSIONS)
                self.assertEqual(
                    self.context.user_data[pdf_bot.STATUS_MESSAGE_ID],
                    99,
                )

    async def test_first_start_asks_language_and_choice_is_remembered(self):
        self.context.user_data.clear()
        self.context.bot.send_message.return_value = SimpleNamespace(message_id=98)

        await pdf_bot.start(self.update, self.context)

        self.assertIn("language", self.context.bot.send_message.await_args.kwargs["text"].lower())
        self.assertNotIn("lang", self.context.user_data)

        self.query.data = "lang:ta"
        await pdf_bot.buttons(self.update, self.context)

        self.assertEqual(self.context.user_data["lang"], "ta")
        self.assertIn("ஒரு கருவியை", self.context.bot.send_message.await_args.kwargs["text"])

    async def test_remove_last_drops_only_the_latest_image(self):
        self.query.data = "flow:remove_last"
        pdf_bot.SESSIONS[self.user_id] = pdf_bot.UserSession(
            "images",
            "collect_images",
            files=[
                pdf_bot.StoredFile("first.jpg", b"first"),
                pdf_bot.StoredFile("second.jpg", b"second"),
            ],
        )

        await pdf_bot.buttons(self.update, self.context)

        remaining = pdf_bot.SESSIONS[self.user_id].files
        self.assertEqual([item.name for item in remaining], ["first.jpg"])
        self.assertIn("1 image(s)", self.context.bot.send_message.await_args.kwargs["text"])

    async def test_user_updates_serialize_per_user_but_not_across_users(self):
        events = []
        first_started = asyncio.Event()
        release_first = asyncio.Event()
        other_finished = asyncio.Event()

        async def run_update(user_id, name):
            async with pdf_bot.user_update_lock(user_id):
                events.append(f"{name}:start")
                if name == "first":
                    first_started.set()
                    await release_first.wait()
                events.append(f"{name}:end")
                if name == "other":
                    other_finished.set()

        first = asyncio.create_task(run_update(1, "first"))
        await first_started.wait()
        same_user = asyncio.create_task(run_update(1, "same"))
        other_user = asyncio.create_task(run_update(2, "other"))
        try:
            await asyncio.wait_for(other_finished.wait(), timeout=1)
            self.assertNotIn("same:start", events)
        finally:
            release_first.set()
            await asyncio.gather(first, same_user, other_user)

        self.assertLess(events.index("first:end"), events.index("same:start"))
        self.assertEqual(pdf_bot.USER_LOCKS, {})

    async def test_final_status_is_sent_after_generated_pdf(self):
        events = []
        next_message_id = 20

        async def send_status(**kwargs):
            nonlocal next_message_id
            events.append("status")
            next_message_id += 1
            return SimpleNamespace(message_id=next_message_id)

        async def delete_status(**kwargs):
            events.append("delete")

        async def send_document(**kwargs):
            events.append("document")

        self.context.bot.send_message.side_effect = send_status
        self.context.bot.delete_message.side_effect = delete_status
        self.context.bot.send_document = AsyncMock(side_effect=send_document)
        self.context.user_data.update({
            pdf_bot.STATUS_MESSAGE_ID: 19,
            pdf_bot.STATUS_CHAT_ID: self.chat_id,
        })
        session = pdf_bot.UserSession("images", "processing")
        pdf_bot.SESSIONS[self.user_id] = session

        await pdf_bot.deliver_outputs(
            self.update,
            self.context,
            session,
            [("images.pdf", b"%PDF-1.4 test")],
            "complete_images",
            "image_name",
        )

        self.assertEqual(events[-1], "status")
        self.assertLess(events.index("document"), len(events) - 1)
        self.assertEqual(self.context.user_data[pdf_bot.STATUS_MESSAGE_ID], next_message_id)


if __name__ == "__main__":
    unittest.main()
