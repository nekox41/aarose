"""Execute the installer cleanup code against isolated disposable directories."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
COMPILER=os.environ.get('INNO_SETUP_PATH') or str(ROOT.parent/'.rea-tools/InnoSetup/ISCC.exe')

@unittest.skipUnless(Path(COMPILER).is_file(),'Inno Setup compiler unavailable')
class InstallerCleanupTests(unittest.TestCase):
    def test_native_cleanup_safety_and_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary)
            owned=base/'owned';owned.mkdir();(owned/'config.ini').write_text('old config')
            (owned/'skins').mkdir();(owned/'skins/one.zip').write_bytes(b'skin')
            custom=base/'custom';custom.mkdir();(custom/'.aarose-skin-library').write_text('aarose')
            (custom/'keep.txt').write_text('unrelated');(custom/'one.fantome').write_bytes(b'skin')
            (custom/'.chroma_art').mkdir();(custom/'.chroma_art/card.jpg').write_bytes(b'card')
            unmarked=base/'unmarked';unmarked.mkdir();(unmarked/'keep.zip').write_bytes(b'keep')
            locked=base/'locked';locked.mkdir();(locked/'locked.zip').write_bytes(b'locked')
            outside=base/'outside';outside.mkdir();(outside/'keep.zip').write_bytes(b'keep')
            linked=base/'linked';linked.mkdir()
            link_created=False
            try:
                (linked/'redirect').symlink_to(outside,target_is_directory=True);link_created=True
            except OSError:
                junction=subprocess.run(["cmd", "/c", "mklink", "/J", str(linked/"redirect"), str(outside)],capture_output=True)
                self.assertEqual(junction.returncode,0,junction.stderr)
                link_created=True
            def quote(value):return str(value).replace("'","''")
            q=lambda name:quote(base/name)
            script=f'''[Setup]
AppName=aarose cleanup test
AppVersion=1
PrivilegesRequired=lowest
CreateAppDir=no
Uninstallable=no
OutputDir={base}
OutputBaseFilename=cleanup-test
DisableWelcomePage=yes
DisableReadyPage=yes
[Code]
#include "{ROOT / 'installer/upgrade_cleanup.iss'}"
procedure Check(Condition: Boolean; const Message: String);
begin
 if not Condition then RaiseException(Message);
end;
procedure CurStepChanged(Step: TSetupStep);
begin
 if Step <> ssPostInstall then Exit;
 Check(_DeleteOwnedTree('{q('owned')}'), 'owned cleanup failed');
 Check(not DirExists('{q('owned')}'), 'owned tree survives');
 Check(_CleanExternalSkinCache('{q('custom')}'), 'custom cleanup failed');
 Check(not FileExists('{q('custom/one.fantome')}'), 'skin survives');
 Check(not DirExists('{q('custom/.chroma_art')}'), 'card cache survives');
 Check(FileExists('{q('custom/keep.txt')}'), 'unrelated file removed');
 Check(_CleanExternalSkinCache('{q('custom')}'), 'retry failed');
 Check(not _CleanExternalSkinCache('{q('unmarked')}'), 'unmarked folder accepted');
 Check(FileExists('{q('unmarked/keep.zip')}'), 'unmarked data removed');
 Check(not _SafeDirectory('C:\\'), 'disk root accepted');
 Check(not _SafeDirectory('relative'), 'relative path accepted');
 Check(not _DeleteOwnedTree('{q('locked')}'), 'locked file falsely reported deleted');
 Check(FileExists('{q('locked/locked.zip')}'), 'locked file lost');
'''
            if link_created:
                script+=f" Check(_DeleteOwnedTree('{q('linked')}'), 'owned link cleanup failed');\n Check(FileExists('{q('outside/keep.zip')}'), 'outside data removed');\n"
            script+=f" SaveStringToFile('{q('passed.txt')}', 'passed', False);\nend;\n"
            source=base/'test.iss';source.write_text(script,encoding='utf-8-sig')
            compiled=subprocess.run([COMPILER,str(source)],capture_output=True,text=True,timeout=60)
            self.assertEqual(compiled.returncode,0,compiled.stdout+compiled.stderr)
            with (locked/'locked.zip').open('rb'):
                run=subprocess.run([str(base/'cleanup-test.exe'),'/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',f'/LOG={base / "run.log"}'],capture_output=True,timeout=60)
            log=(base/'run.log').read_text(encoding='utf-8-sig',errors='replace')
            self.assertEqual(run.returncode,0,log)
            self.assertTrue((base/'passed.txt').is_file(),log)

if __name__=='__main__':unittest.main()
