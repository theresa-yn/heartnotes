"""Back up Google-account reflections, then publish the verified Heartnotes release only after review."""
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

def records():
    email = google('config','get-value','account')
    if not email or '@' not in email or email.endswith('gserviceaccount.com'):
        raise SystemExit('Use your own Google account in Cloud Shell.')
    users = post(AUTH, {'email':[email]}).get('users',[])
    if len(users)!=1 or users[0].get('email','').casefold()!=email.casefold():
        raise SystemExit('No matching Heartnotes Google sign-in. Check your original sign-in method. Nothing was changed.')
    uid = users[0]['localId']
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
            raise SystemExit('No cloud reflections matched this Google account. This does not check phone-only or browser data.')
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
    "docs/sw.js": "5cac3dc6dc36fe0410ab3462c6f72039c4428b66353f4a995ad90e639100f0e3",
    "docs/manifest.json": "a806d483ff35f76b5e45ad6994435f4bd22947e65bcbbd6675c2e6b2428b257b",
    "docs/icon-512.png": "59e1d7f7cfd419c0d263cf61e46c400909759dab49ab49a40f468021d2c7fc63",
    "docs/index.html": "fe6cec2a087523fa258f38800b283f814ab6938710a06463d765308ff6a2df58",
    "docs/apple-touch-icon.png": "6170573d407655201eca9445c29de27839e2170c996142756e23f53582549c11",
    "docs/offline.html": "eabd92e4358bc2c1054f624265cee867b2def984360e8e2f62b526c7bcc1c9ca",
    "firebase.heartnotes-xyz.json": "34ff919ca7189b7b6ddeae4b0a827ef3a1307cf02223b6b1ac6e15722a22cd2e"
}

def fingerprint(doc):
    return hashlib.sha256(json.dumps(doc,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def publish():
    import tempfile
    os.umask(0o077)
    saved=set()
    def snapshot():
        for doc in records():
            saved.add(fingerprint(doc))
            yield doc
    path=Path.home()/('Heartnotes-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d-%H%M%S')+'.zip')
    counts=archive(snapshot(), path)
    print('Private ZIP checked:',path)
    print(json.dumps(counts,indent=2))
    if shutil.which('cloudshell'):
        subprocess.run(['cloudshell','download',str(path)],check=False)
    if counts['unresolved_image_fields'] or not counts['distinct_embedded_photos']:
        raise SystemExit('Stopped before deployment. Could not verify all expected photos.')
    print('Open the downloaded ZIP. Check the notes and photos, including older entries.')
    print('Only this Google account’s Firestore reflections and embedded photos are included.')
    print('If anything is missing or only on another device or account, press Enter to stop.')
    answer=input('If everything is backed up, type PUBLISH to release to heartnotes-xyz.web.app: ')
    if answer.strip()!='PUBLISH':
        raise SystemExit('Deployment cancelled. Your private backup is still available.')
    if saved!={fingerprint(doc) for doc in records()}:
        raise SystemExit('Journal changed during verification. Please make a fresh backup.')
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
    print('Firebase Hosting release completed. Keep your ZIP private.')

if __name__=='__main__':
    try:
        publish()
    except urllib.error.HTTPError as e:
        raise SystemExit(f'Google returned HTTP {e.code}. Check Google account and project permissions. No deployment started.')
