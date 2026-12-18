"""Back up your own Heartnotes reflections, then publish the verified Heartnotes release only after review."""
import getpass
import re
import unicodedata
import base64
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

PROJECT = 'spiritual-journey-e3330'
ROOT = f'projects/{PROJECT}/databases/(default)/documents'
AUTH = f'https://identitytoolkit.googleapis.com/v1/projects/{PROJECT}/accounts:lookup'
QUERY = f'https://firestore.googleapis.com/v1/{ROOT}:runQuery'

def google(*args):
    return subprocess.check_output(['gcloud', *args], text=True).strip()

def post(url, data):
    token = google('auth', 'print-access-token')
    request = urllib.request.Request(url, json.dumps(data).encode(), {
        'Content-Type':'application/json', 'Authorization':'Bearer '+token,
        'x-goog-user-project':PROJECT})
    with urllib.request.urlopen(request,timeout=120) as response:
        return json.load(response)

def normalized(text):
    return ' '.join(unicodedata.normalize('NFC',text).casefold().split())

def choose_journal():
    print("Use the email or phone number you personally used to sign in to Heartnotes.")
    print("Your email or phone will be visible here. Do not enter a password. Press Ctrl+C to stop.")
    while True:
        identifier=input('Heartnotes email or phone with country code: ').strip()
        if not identifier:
            print('Nothing entered yet. Type your email first, then press Enter.')
            continue
        if re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',identifier):
            key='email'
            identifier=identifier.casefold()
            break
        identifier=re.sub(r'[() .-]', '',identifier)
        if re.fullmatch(r'\+[1-9][0-9]{6,14}',identifier):
            key='phoneNumber'
            break
        print('Please enter a full email such as name@example.com or a phone starting with + and country code.')
    users=post(AUTH,{key:[identifier]}).get('users',[])
    if len(users)!=1 or users[0].get(key,'').casefold()!=identifier:
        raise SystemExit('No matching Heartnotes sign-in. Nothing was published.')
    print("Next, copy a short phrase from a note you can see in Heartnotes. It will be invisible while you paste or type it.")
    while True:
        confirm=normalized(getpass.getpass('Note title or text (at least 12 characters, hidden): '))
        if len(confirm)>=12:
            break
        print('Please try again with a longer phrase, then press Enter.')
    return users[0]['localId'],confirm

def matches(doc,phrase):
    return any(phrase in normalized(doc['fields'].get(field,{}).get('stringValue',''))
               for field in ('title','reflection','text','content','body'))

def records(uid):
    query = {'from':[{'collectionId':'reflections'}],
             'where':{'fieldFilter':{'field':{'fieldPath':'userId'},'op':'EQUAL','value':{'stringValue':uid}}},
             'orderBy':[{'field':{'fieldPath':'__name__'},'direction':'ASCENDING'}],'limit':20}
    cursor = None
    snapshot = None
    while True:
        body={'structuredQuery':query}
        if snapshot:
            body['readTime']=snapshot
        page=post(QUERY,body)
        count=0
        for result in page:
            if 'error' in result:
                raise ValueError('Firestore read failed')
            if 'readTime' in result and not snapshot:
                snapshot=result['readTime']
            if 'document' not in result:
                continue
            doc=result['document']
            if doc['fields']['userId']['stringValue']!=uid or doc['name']==cursor:
                raise ValueError('Unexpected response')
            cursor=doc['name']
            yield doc
            count+=1
        if count<20:
            break
        query['startAt']={'values':[{'referenceValue':cursor}],'before':False}

def unpack(v):
    if 'arrayValue' in v:
        return [unpack(x) for x in v['arrayValue'].get('values',[])]
    if 'mapValue' in v:
        return {k:unpack(x) for k,x in v['mapValue'].get('fields',{}).items()}
    return next(iter(v.values()),None)

def archive(source, path):
    photos=set()
    unresolved=0
    count=0
    last=None
    try:
        with zipfile.ZipFile(path,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
            for count,doc in enumerate(source,1):
                if doc['name']==last:
                    raise ValueError('Repeated document')
                last=doc['name']
                folder=f'notes/{count:06d}/'
                z.writestr(folder+'original.json',json.dumps(doc,ensure_ascii=False))
                data={k:unpack(x) for k,x in doc['fields'].items()}
                text='\n\n'.join(str(data[k]) for k in ('title','date','createdAt','reflection','content','text','body') if data.get(k))
                z.writestr(folder+'note.txt',text)
                images=data.get('images') or []
                if not isinstance(images,list):
                    images=[images]
                refs=[]
                for image in [*images,data.get('image')]:
                    if not image:
                        continue
                    if not isinstance(image,str) or not image.startswith('data:image/') or ';base64,' not in image:
                        unresolved+=1
                        continue
                    kind,payload=image.split(';base64,',1)
                    try:
                        blob=base64.b64decode(''.join(payload.split()),validate=True)
                        if not blob:
                            raise ValueError()
                    except ValueError:
                        unresolved+=1
                        continue
                    ext={'jpeg':'jpg','png':'png','webp':'webp','gif':'gif','heic':'heic','avif':'avif'}.get(kind[11:],'bin')
                    name='photos/'+hashlib.sha256(blob).hexdigest()+'.'+ext
                    if name not in photos:
                        z.writestr(name,blob)
                        photos.add(name)
                    if name not in refs:
                        refs.append(name)
                z.writestr(folder+'photos.txt','\n'.join(refs))
            summary={'notes':count,'distinct_embedded_photos':len(photos),'unresolved_image_fields':unresolved}
            z.writestr('counts.json',json.dumps(summary,indent=2))
        if not count:
            path.unlink()
            raise SystemExit('The backup returned no records. Nothing was published.')
        with zipfile.ZipFile(path) as check:
            if check.testzip() is not None or len([k for k in check.namelist() if k.endswith('/original.json')])!=count:
                raise ValueError('Archive verification failed')
        return summary
    except FileExistsError:
        raise
    except Exception:
        if path.exists():
            print('Incomplete backup. Do not rely on it.',file=sys.stderr)
        raise

FILES={
    "docs/icon-192.png": "7a13fc3925a66da4271a892911867e1d225a2289bbbb3074e0ef3a868caac781",
    "docs/sw.js": "e4d612b6b8fb5fb687c39f5c32140f38e1e446916404cd6b69b88378247da12c",
    "docs/manifest.json": "a806d483ff35f76b5e45ad6994435f4bd22947e65bcbbd6675c2e6b2428b257b",
    "docs/icon-512.png": "59e1d7f7cfd419c0d263cf61e46c400909759dab49ab49a40f468021d2c7fc63",
    "docs/index.html": "bfbef0de1abb8e830a1532e06abd0e2896969f00a414b9fbedfa03dcf9dde46e",
    "docs/apple-touch-icon.png": "6170573d407655201eca9445c29de27839e2170c996142756e23f53582549c11",
    "docs/offline.html": "64acf658d7f2cfd234eef310e81a96c150378c178dbf60b5176ffaf0e9b9fbf2",
    "firebase.heartnotes-xyz.json": "34ff919ca7189b7b6ddeae4b0a827ef3a1307cf02223b6b1ac6e15722a22cd2e"
}

def fingerprint(doc):
    return hashlib.sha256(json.dumps(doc,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def title_digest(doc):
    title=doc['fields'].get('title',{}).get('stringValue','')
    return hashlib.sha256(normalized(title).encode()).hexdigest()[:24]

def publish(backup_only=False, verified=None):
    import tempfile
    os.umask(0o077)
    if verified is not None:
        uid,digest,minimum=verified
        if not backup_only or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',uid) or not re.fullmatch(r'[a-f0-9]{24}',digest) or not minimum.isdecimal() or int(minimum)<1:
            raise SystemExit('Invalid backup request.')
    else:
        uid,phrase=choose_journal()
    expected=set()
    recognized=False
    print('Checking your selected account for the note. No journal contents will be printed.')
    for doc in records(uid):
        expected.add(fingerprint(doc))
        recognized=recognized or (title_digest(doc)==digest if verified is not None else matches(doc,phrase))
    if not expected:
        raise SystemExit('No cloud notes matched this sign-in. Keep your original Heartnotes tab open. Nothing was published.')
    if not recognized:
        raise SystemExit('The note was not found in this account. Check spelling or your sign-in. Nothing was published.')
    if verified is not None and len(expected)<int(minimum):
        raise SystemExit(f'Only {len(expected)} records found. Expected at least {minimum}. Nothing changed.')
    saved=set()
    def snapshot():
        for doc in records(uid):
            saved.add(fingerprint(doc))
            yield doc
    path=Path.home()/('Heartnotes-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d-%H%M%S')+'.zip')
    counts=archive(snapshot(), path)
    if saved!=expected:
        raise SystemExit('The journal changed while creating the backup. Nothing was published. Please try again.')
    with zipfile.ZipFile(path) as check:
        restored={fingerprint(json.loads(check.read(name))) for name in check.namelist() if name.endswith('/original.json')}
        if restored!=expected or counts['notes']!=len(expected):
            raise SystemExit('ZIP contents differ from Firebase. Keep the original journal.')
    print('Private ZIP checked:',path)
    print(json.dumps(counts,indent=2))
    if shutil.which('cloudshell'):
        subprocess.run(['cloudshell','download',str(path)],check=False)
    print('If needed, use Cloud Shell Download with the ZIP path printed above.')
    if backup_only:
        print('Backup only. No changes made to the app or journal.')
        print('Check counts.json, notes and photos in your private ZIP.')
        if counts['unresolved_image_fields']:
            print('Warning: some photos could not be extracted. Keep the original records.')
        return
    if counts['unresolved_image_fields'] or not counts['distinct_embedded_photos']:
        raise SystemExit('Stopped before deployment. Could not verify all expected photos.')
    print('Open the downloaded ZIP. Check the notes and photos, including older entries.')
    print('Only the selected Heartnotes account’s cloud reflections and embedded photos are included.')
    print('If anything is missing or only on another device or account, press Enter to stop.')
    answer=input('If everything is backed up, type PUBLISH to release to heartnotes-xyz.web.app: ')
    if answer.strip()!='PUBLISH':
        raise SystemExit('Deployment cancelled. Your private backup is still available.')
    if saved!={fingerprint(doc) for doc in records(uid)}:
        raise SystemExit('Journal changed during verification. Please make a fresh backup.')
    deploy_design()

def publish_after_local_backup():
    print('Design only • heartnotes-xyz.web.app')
    print('This option never reads or uploads your journal. It cannot check the copy on your Mac.')
    print('Open your downloaded private backup and compare it with Heartnotes, including older notes and photos.')
    print('A Safari page archive or an empty cloud search does not confirm a complete backup.')
    print('If you have no verified copy, anything is missing, or you have unsaved changes, press Enter to stop.')
    print('Publishing updates Firebase Hosting only. Notes stored only on a device may not appear in the cloud timeline.')
    if input('Only if you checked all your writing and photos, type PUBLISH to update the design: ').strip()!='PUBLISH':
        raise SystemExit('Stopped. Nothing was published.')
    deploy_design()

def deploy_design():
    import tempfile
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as directory:
        for name,expected in FILES.items():
            data=(Path(__file__).resolve().parent/name).read_bytes()
            if hashlib.sha256(data).hexdigest()!=expected:
                raise SystemExit('Release file mismatch. Deployment cancelled.')
            dest=Path(directory)/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(data)
        subprocess.run(['firebase','deploy','--project',PROJECT,'--config','firebase.heartnotes-xyz.json',
                         '--only','hosting:heartnotes-xyz'],cwd=directory,check=True)
    print('Firebase Hosting release completed. Keep your backup private.')

if __name__=='__main__':
    try:
        if len(sys.argv)==5 and sys.argv[1]=='--backup-verified':
            publish(backup_only=True,verified=sys.argv[2:])
        elif sys.argv[1:]==['--backup-only']:
            publish(backup_only=True)
        elif sys.argv[1:]==['--design-only']:
            publish_after_local_backup()
        elif not sys.argv[1:]:
            publish()
        else:
            raise SystemExit('Unknown option. Nothing was published.')
    except urllib.error.HTTPError as e:
        raise SystemExit(f'Google returned HTTP {e.code}. Check Google account and project permissions. No deployment started.')
