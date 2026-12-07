MAIL MANAGER SETUP

What it is
One app that generates the addresses, reads your catch all inbox, and shows each address with its Sony emails, code and status.

Step 1. Get a database address from Neon
Open your Neon project (or create one), click Connect, and copy the connection string. It starts with postgresql://

Step 2. Put the code on GitHub
Create a new PRIVATE repository, for example mail-manager, and upload everything in this folder. Do not upload a real secrets file. The .gitignore already skips secrets.toml.

Step 3. Deploy on Streamlit Community Cloud
1. Click Create app, choose the repository, branch main, and main file app.py.
2. Open Advanced settings and paste the Secrets from .streamlit/secrets.toml.example, with your real values:
   APP_PASSWORD  a long password for signing in to this app
   DATABASE_URL  the Neon string from step 1
   MAIL_DOMAIN   moskiventures.org
   IMAP_HOST     mail.privateemail.com
   IMAP_USER     inbox@moskiventures.org
   IMAP_PASSWORD the password of that mailbox
   IMAP_FOLDERS  INBOX,Spam,Junk
3. Deploy.

Step 4. Check the mailbox settings
Confirm the IMAP server name and port (993 with SSL) on Namecheap's Private Email client setup page. If sign in fails, the app shows the reason at the top of the page.

Using it
Generate tab: make a batch, copy the list or download the CSV. Every address is saved.
Addresses tab: filter by status or label, change the status of one address or many, and open an address to see its mail.
All mail tab: every message newest first, with the code on top. Mail found in the spam folder is marked with the folder name.
Press Check for new mail to fetch the latest. It also checks when you open the app.

Good to know
The app reads mail without marking it as read in your inbox.
Mail sent to an address you never generated is still saved, and the address is added to the list.
The very first check reads only the newest 500 messages, and each check reads up to 300 per folder. Press the button again to continue.

The 6 month timer
Marking an address as delivered starts its timer. When the time is up, the app moves it to pending deactivation and lists it on the Today tab. After you deactivate it on PSN, press Done and it goes back to available. For accounts sold before you used the app, open the address and set the date it was used. To change the length, add COOLDOWN_MONTHS = "6" (or another number) to the secrets.

Storage
Each email's text and code are saved in the Neon database. The Storage tab shows how full it is and can delete old copies. The originals always stay in the Private Email inbox.

Account setup and 2 step codes
Add SECRET_KEY to the secrets first (the Set up tab shows a fresh key to copy). Keep a backup of it.
Set up tab: shows the next email, a generated password and a box for the 2 step key. Paste the key from Sony's QR screen and the app shows the live code to finish setup. Save account stores the password and key encrypted.
Accounts tab: open an account to see its password and its live 2 step code, like the Authenticator app.

Safety settings (optional secrets)
EMAIL_RETENTION_DAYS = "30"   App copies of emails older than this are deleted. 0 keeps them forever.
IDLE_MINUTES = "30"           Sign out after this long without activity.
The app will not start without DATABASE_URL, so it can never quietly save to a temporary file.

Games
Tag each account with its games (in Set up, Generate, Accounts, or many at once inside a Games folder). New game names are created as you type them.
Games tab, Bundles: accounts grouped by their exact set of games. These folders are made automatically.
Games tab, Single games: one folder per game, with every account that includes it. Renaming a folder to an existing name merges them.
Today: pick what the customer wants, and optionally "Exactly these games", to get the next matching account.

Quick find and sales
The search bar above the tabs finds an account by email, Online ID, customer name or WhatsApp number, and shows its password, live 2 step code, latest Sony code and who bought it.
When you press Mark delivered, open "Customer details" to record the name, WhatsApp number and price. The Sales tab shows totals for today, this week, this month and all time, every sale (editable), each customer's purchases, and a CSV download. Sales are included in backups.

Adding accounts you already have
Add tab, "Add one existing account": email (any provider), password, 2 step key, Online ID, games, and whether it is ready, sold (with the date) or due for deactivation.
Add tab, "Import many": download the template, fill it in Google Sheets or Excel, download as CSV and upload. Every row is checked before anything is saved; rows with problems are skipped and listed. Delete the CSV afterwards, since it holds passwords.
Accounts on Gmail, Yahoo or other providers can be tracked, but the app cannot read their emails; only moskiventures.org mail reaches the inbox.

Backup codes and the WhatsApp import
Accounts can hold PSN backup codes. Each works once: quick find and the account details show the next unused code with a "Mark this code as given" button, and how many are left.
Add tab, "From WhatsApp": export the chat with media from WhatsApp and upload the zip. Every message with an email, games and password is paired with the screenshot sent after it, and the backup codes are read from it. Codes the app is unsure of are listed under Check. Fix anything in the table, then Import.
Game codes: short codes like gwmk11 are split into pieces (gw + mk11). Say what each piece means once in the "Game codes" list.
packages.txt installs the text readers on Streamlit Cloud; the first screenshot read after a reboot takes a little longer.

Keys from Google Authenticator
Add tab, "From Google Authenticator": in Authenticator, menu, Transfer accounts, Export accounts, pick the PlayStation accounts, screenshot every QR code, upload them all. Keys are matched to accounts by the email in their name. "Code now" should match Authenticator, which proves the key was read right. Accounts with a key show a live 2 step code that never runs out. Delete the screenshots afterwards.

Dates for imported accounts
Your brother sends accounts on WhatsApp when they are due for deactivation, and you send them back in the same chat once deactivated. The WhatsApp import reads the chat in order and asks which name is you. An account he sent that you have not sent back comes in as "Deactivate", due on the day he sent it. An account you sent back comes in as "Ready". If an account went round more than once, only the latest round counts. Your reply needs the email in it; if you only wrote "done", set the State in the table yourself. After you deactivate and press Done (or "Mark all done" for a batch), the account is ready to sell, and the next sale starts a new 6 months.
The Google Authenticator import only adds keys; it never changes dates or states.

Backup codes, then Authenticator
Accounts use their backup codes first. When 3 or fewer are left, or none, the account offers "Switch to Authenticator": upload the QR screenshot from PSN (or paste the key), and it shows live codes from then on. The Today tab lists accounts running out of codes.
