"""Подготовка учётных записей AOS через публичный SOAP API."""
import argparse
import csv
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

NS = 'com.advantage.online.store.accountservice'
ROOT = Path(__file__).resolve().parent
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def soap(url, operation, fields):
    body = ''.join(f'<a:{k}>{escape(str(v))}</a:{k}>' for k, v in fields.items())
    xml = (f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" xmlns:a="{NS}">'
           f'<s:Body><a:{operation}>{body}</a:{operation}></s:Body></s:Envelope>')
    req = urllib.request.Request(url, xml.encode(),
          {'Content-Type': 'text/xml; charset=UTF-8', 'SOAPAction': NS + '/' + operation})
    with OPENER.open(req, timeout=30) as response:
        tree = ET.fromstring(response.read())
    return {e.tag.split('}')[-1]: e.text for e in tree.iter() if len(e) == 0}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', default='localhost')
    p.add_argument('--account-port', type=int, default=18081)
    p.add_argument('--count', type=int, default=500)
    p.add_argument('--prefix', default='nt261201')
    p.add_argument('--password', default='NtTest123')
    args = p.parse_args()
    if not 1 <= args.count <= 9999 or len(args.prefix) > 10 or not args.prefix.isalnum():
        p.error('Count: 1..9999; prefix: up to 10 letters/digits')
    url = f'http://{args.host}:{args.account_port}/accountservice/ws'

    def create(i):
        login = f'{args.prefix}{i:04d}'
        row = dict(login=login, password=args.password, firstName='Load', lastName='Tester',
                   countryCode='us', city='Los Angeles', state='CA', address='100 Test Street',
                   zip='90001', phone='2025550145')
        status = soap(url, 'AccountCreateRequest', dict(lastName=row['lastName'],
          firstName=row['firstName'], loginName=login, countryId='United States,us',
          stateProvince=row['state'], cityName=row['city'], address=row['address'],
          zipcode=row['zip'], phoneNumber=row['phone'], email=login+'@example.com',
          password=row['password'], accountType='USER', allowOffersPromotion='false', aobUser='false'))
        if status.get('success') != 'true' and status.get('reason') != 'User name already exists':
            raise RuntimeError(f'{login}: {status.get("reason")}')
        check = soap(url, 'AccountLoginRequest',
                     dict(loginUser=login, email='', loginPassword=args.password))
        if check.get('success') != 'true' or not check.get('token'):
            raise RuntimeError(f'{login}: login failed')
        import base64
        auth = 'Basic '+base64.b64encode(f'{login}:{args.password}'.encode()).decode()
        logout = soap(url, 'AccountLogoutRequest', dict(loginUser=check['userId'], base64Token=auth))
        if logout.get('success') != 'true':
            raise RuntimeError(f'{login}: logout failed')
        return row

    rows = []
    for i in range(1,args.count+1):
        rows.append(create(i))
        if i % 50 == 0 or i == args.count:
            print(f'Checked {i}/{args.count}', flush=True)
    target = ROOT/'data/users.csv'
    target.parent.mkdir(exist_ok=True)
    temporary = target.with_suffix('.tmp')
    with temporary.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    temporary.replace(target)
    print(target)


if __name__ == '__main__':
    main()
