import json, tempfile, zipfile, subprocess, time
from pathlib import Path
from scripts.release import sha, verify, OUT, LOG, MAC, WIN, BUILD, compare, windows_package
report=json.loads((LOG/"archives.json").read_bytes())
for archive in (WIN,MAC):
    with tempfile.TemporaryDirectory(dir=BUILD,prefix='Повторная приёмка ') as tmp:
        dest=Path(tmp)/'Новый пользователь'
        dest.mkdir()
        z=OUT/archive
        expected=report[archive]
        assert sha(z)==expected['sha256']
        if archive==WIN:
            with zipfile.ZipFile(z) as packed:
                packed.extractall(dest)
            test=compare(dest/'Samgai',windows_package.DEST)
            assert windows_package.static_check(dest/'Samgai')==expected['static']
            models=dest/'Samgai/models'
        else:
            subprocess.run(['ditto','-x','-k',z,dest],check=True)
            test=compare(dest,BUILD/'mac')
            subprocess.run(['codesign','--verify','--deep','--strict',dest/'Samgai.app'],check=True)
            models=dest/'Samgai.app/Contents/Resources/models'
            verify(models)
        assert sha(models/'manifest.json')==expected['manifest_sha256']
        assert all(v==expected[k] for k,v in test.items())
        print(archive,test,'OK', flush=True)
        if archive==MAC:
            home=Path(tmp)/'Чистый профиль'
            home.mkdir()
            env=dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin',HOME=str(home),CFFIXED_USER_HOME=str(home),TMPDIR=str(home),HF_HOME=str(home/'hf'),SAMGAI_HOME=str(home/'Samgai'),SAMGAI_AUDIT='1',LANG='en_US.UTF-8')
            t=time.perf_counter()
            p=subprocess.run([dest/'Check.command'],capture_output=True,cwd=home,env=env,stdin=subprocess.DEVNULL,timeout=480)
            print((p.stdout+p.stderr).decode('utf-8','replace').replace(tmp,'<clean>'), flush=True)
            assert p.returncode==0 and b'SELF-CHECK OK' in p.stdout+p.stderr
            print('Check.command OK',time.perf_counter()-t,flush=True)
print('CLEAN BOTH OK')
