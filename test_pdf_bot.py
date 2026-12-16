import unittest
from io import BytesIO
from types import SimpleNamespace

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
    def test_main_menu_contains_all_requested_tools_in_both_languages(self):
        expected = {
            "menu:images",
            "menu:merge",
            "menu:split",
            "menu:compress",
            "menu:pdf_images",
            "menu:more",
            "menu:language",
        }
        for language in ("en", "ta"):
            context = SimpleNamespace(user_data={"lang": language})
            keyboard = pdf_bot.main_menu_keyboard(context)
            self.assertEqual(
                {button.callback_data for row in keyboard.inline_keyboard for button in row},
                expected,
            )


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


if __name__ == "__main__":
    unittest.main()
