"""REG follow-up for independently reviewed Markdown and multi-root edge cases."""
from tests.test_markdown_save_lock_reg import Base, L, PANE, PANE2
from lantern.working_copy import WorkingCopyError
from lantern import markdown_merge as mm

class ReviewRegressions(Base):
    def save(self,pane=PANE,**kw):
        return self.store.save("doc.md",expect_hash=kw.pop("expect_hash",None),expect_saved_version="",pane_instance_id=pane,**kw)

    def test_reg_stale_adjacent_external_insertion_not_duplicated(self):
        self.stage(L("A","b","c","d"))
        self.f.write_bytes(L("X","a","b","c","d"))
        out=self.save()
        self.assertEqual(self.f.read_bytes(),L("X","A","b","c","d"))
        self.assertFalse(out["conflicts"])
        self.assertEqual(self.T(),self.f.read_bytes())
        self.assertEqual(self.U(),self.f.read_bytes())

    def test_reg_stale_adjacent_external_insertion_empty_scope_is_identity(self):
        self.stage(L("A","b","c","d"))
        self.f.write_bytes(L("X","a","b","c","d"))
        self.save(scope=[])
        self.assertEqual(self.f.read_bytes(),L("X","a","b","c","d"))
        self.assertEqual(self.T(),L("a","b","c","d"))
        self.assertEqual(self.U(),L("X","A","b","c","d"))

    def test_reg_first_lock_uses_actual_editor_base_not_accepted_baseline(self):
        self.f.write_bytes(L("a","B-outside","c","d"))
        seen=self.state()["realVersion"]
        self.f.write_bytes(L("a","b","c","d"))
        self.store.write("doc.md",L("a","B-outside","C-typed","d").decode(),expect_hash=None,
                         base_version=seen,user_draft=True,pane_instance_id=PANE,lock=True)
        self.store.flush_lock("doc.md",PANE)
        self.assertEqual(self.f.read_bytes(),L("a","b","C-typed","d"))

    def test_reg_same_pane_save_does_not_publish_newer_draft(self):
        v1=self.stage(L("A","b","c","d"))["hash"]
        v2=self.stage(L("A","B","c","d"))["hash"]
        self.assertNotEqual(v1,v2)
        with self.assertRaises(WorkingCopyError) as err:
            self.save(expect_hash=v1)
        self.assertEqual(err.exception.status,409)
        self.assertEqual(self.f.read_bytes(),L("a","b","c","d"))
        self.assertEqual(self.U(),L("A","B","c","d"))

    def test_reg_held_conflict_after_joining_adjacent_line(self):
        self.stage(L("A-mine","b","c","d"))
        self.stage(L("A-outside","b","c","d"),PANE2)
        self.save(PANE2)
        self.assertEqual(len(self.save()["conflicts"]),1)
        self.stage(L("A-mine joined","c","d"))
        out=self.save()
        self.assertEqual(self.f.read_bytes(),L("A-outside","b","c","d"))
        self.assertEqual(self.U(),L("A-mine joined","c","d"))
        self.assertEqual(len(out["conflicts"]),1)
