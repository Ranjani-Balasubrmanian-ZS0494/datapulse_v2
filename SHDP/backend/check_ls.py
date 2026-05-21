from dotenv import load_dotenv
import os, requests, json
from azure.identity import ClientSecretCredential
load_dotenv()
cred = ClientSecretCredential(os.getenv("AZURE_TENANT_ID"), os.getenv("AZURE_CLIENT_ID"), os.getenv("AZURE_CLIENT_SECRET"))
tok = cred.get_token("https://management.azure.com/.default").token
sub = os.getenv("AZURE_SUBSCRIPTION_ID")
rg = os.getenv("AZURE_RESOURCE_GROUP")
fac = os.getenv("AZURE_FACTORY_NAME")
url = f"https://management.azure.com/subscriptions/{sub}/resourceGroups/{rg}/providers/Microsoft.DataFactory/factories/{fac}/linkedservices/test_ls?api-version=2018-06-01"
r = requests.get(url, headers={"Authorization": f"Bearer {tok}"})
ls = r.json()
props = ls.get("properties", {})
tp = props.get("typeProperties", {})
print("Type:", props.get("type"))
print("TypeProperty keys:", list(tp.keys()))
cs = tp.get("connectionString", "")
if isinstance(cs, dict):
    val = cs.get("value", "")
    print("connString (SecureString):", val[:250])
else:
    print("connString:", str(cs)[:250])
su = tp.get("serviceUri", "")
print("serviceUri:", su)
print("url:", tp.get("url", ""))
