import hitcronet

response = hitcronet.get("https://tls.browserleaks.com/json")
print(response.text)

# assert 1 == 2
# from hitcronet import requests
#
# with requests.Session() as session:
#     session.headers.update({"Accept": "application/json"})
#     response = session.get("https://tls.browserleaks.com/json")
#     print(response.status_code, response.json())