from datetime import date
import unittest
from unittest.mock import patch
from expense_bot import expense_sheet as sh


@patch.dict("os.environ", {"HG_EXPENSE_SHEET_ID": "old", "HG_EXPENSE_SHEET_ID_2027": "new"}, clear=True)
class YearTests(unittest.TestCase):
    @patch.object(sh, "_get_client")
    def test_year_and_tab(self, client):
        for day, book, tab in [(date(2026,12,31),"old","12월"), (date(2027,1,1),"new","1월"), (date(2027,2,1),"new","2월")]:
            sh.get_worksheet(day)
            client.return_value.open_by_key.assert_called_with(book)
            client.return_value.open_by_key.return_value.worksheet.assert_called_with(tab)
            self.assertTrue(sh.spreadsheet_url(day,0).endswith(f"/{book}/edit#gid=0"))

    @patch.object(sh, "_get_client")
    def test_unconfigured(self, client):
        with self.assertRaisesRegex(ValueError, "2028"):
            sh.get_worksheet(date(2028,1,1))
        client.return_value.open_by_key.assert_not_called()

    @patch.object(sh, "_get_client")
    def test_no_creation(self, client):
        book = client.return_value.open_by_key.return_value
        book.worksheet.side_effect = sh.gspread.WorksheetNotFound("missing")
        with self.assertRaisesRegex(ValueError, "2027.*3월"):
            sh.get_worksheet(date(2027,3,1))
        book.add_worksheet.assert_not_called()
