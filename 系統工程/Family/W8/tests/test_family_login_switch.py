"""Regression tests with synthetic registrations. Never call a provider."""
from datetime import datetime, timezone
import unittest
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import family_conversation_lease as lease

NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)

def register(house, suffix='20260101000000', status='登入', sha='one'):
    return dict(encoding='utf-8', sha=sha, content=f'Key {house}{suffix}\nStatus {status}\n',
                display_url=f'https://github.com/{lease.LOGIN_REPOSITORY}/blob/main/login/{house}登入檔.md')

def switch(house, before):
    snapshot=lease.read_login_snapshot(house,before)
    return lease.prepare_login(snapshot,snapshot,confirmed=True,now=NOW)

class LoginTests(unittest.TestCase):
    def test_current_work(self):
        for house in sorted(lease.HOUSEHOLDS):
            record=register(house)
            key=lease.read_login_snapshot(house,record).record.key
            for sep in ('\n','\n\n','\r\n\r\n'):
                receipt=lease.RECEIPT_HEADER+sep+key
                turns=[dict(role='assistant',content=receipt),dict(role='user',content=receipt)]
                turns.extend(dict(role='assistant',content='操作結果') for _ in range(60))
                self.assertEqual(lease.find_receipt(house,turns),receipt)
                self.assertEqual(lease.verify_new_work(house,3,receipt,record).number,3)
            self.assertIsNone(lease.find_receipt(house,[dict(role='user',content=receipt)]))
            self.assertIsNone(lease.receipt_key(house,'> '+receipt))
            newer=register(house,'20260101010000')
            with self.assertRaises(PermissionError):
                lease.check_menu_login(house,receipt,newer)
            other=next(h for h in lease.HOUSEHOLDS if h!=house)
            with self.assertRaises(PermissionError):
                lease.read_login_snapshot(house,register(other))
    def test_switch_order_and_conflict(self):
        for house in sorted(lease.HOUSEHOLDS):
            before=register(house)
            first=lease.read_login_snapshot(house,before)
            change=switch(house,before)
            result={**before,'content':change.markdown(),'sha':'two'}
            emitted=[]
            def resume(selection,receipt,readback):
                self.assertEqual(emitted,[receipt])
                return lease.verify_new_work(house,selection,receipt,readback).number
            self.assertEqual(lease.finish_switch(change,result,selection=7,show_receipt=emitted.append,resume=resume),7)
            self.assertEqual(emitted,[lease.RECEIPT_HEADER+'\n'+change.record.key])
            with self.assertRaises(PermissionError):
                lease.prepare_login(first,lease.read_login_snapshot(house,result),confirmed=True,now=NOW)
            self.assertIsNone(lease.prepare_login(first,first,confirmed=False,now=NOW))
            with self.assertRaises(ValueError):
                lease.finish_switch(change,before,selection=7,show_receipt=emitted.append,resume=resume)
            self.assertEqual(len(emitted),1)
    def test_logout(self):
        for house in sorted(lease.HOUSEHOLDS):
            change=switch(house,register(house))
            current=register(house,change.record.key[len(house):],sha='two')
            receipt=lease.complete_login(change,current)
            logout=lease.check_menu_login(house,receipt,current,logout=True)
            self.assertEqual(logout.record.key,change.record.key)
            self.assertEqual(logout.version,'two')
            with self.assertRaises(ValueError): logout.verify(current)
            after={**current,'sha':'three','content':logout.markdown()}
            self.assertEqual(logout.verify(after).status,'登出')
            with self.assertRaises(PermissionError):
                lease.check_menu_login(house,receipt,after,logout=True)
            with self.assertRaises(PermissionError):
                lease.check_menu_login(house,receipt,register(house,'20260103120000'),logout=True)

if __name__=='__main__': unittest.main()
