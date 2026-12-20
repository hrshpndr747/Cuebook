# Cuebook

Save the links and available subtitles from your own YouTube channel. Each caption track becomes a numbered Markdown transcript with clickable start times and a separate timed SRT file. Cuebook runs on your computer with Python 3.10 or later and a browser. It needs no pip packages, video downloads, browser extensions or speech models.

## Start here

1. Extract the entire ZIP to a private folder where you can write files. Get [Python 3.10 or newer](https://www.python.org/downloads/) if needed.
2. On Windows, double-click **Start-Windows.cmd**. On macOS or Linux, open a terminal in the extracted Cuebook folder and run **python3 cuebook.py**. The included shell launcher also works with **sh Start-Mac-Linux.command**.
3. Leave the terminal open. A local browser tab will open automatically. If it does not, copy the full private address from the terminal into a browser on the same computer. Opening dashboard.html directly will not start the app.
4. Try **Local files** with **Examples/Coast.srt** for a quick test without Google. Use **Open output folder** to view the files. For a full channel export, use the steps below.

## Connect your channel

### One Google account

1. Sign in to [Google Cloud Personal mode](https://console.cloud.google.com/auth/overview/personal) with the account that owns your channel. Choose this mode only for a project restricted permanently to its creator. For an existing external or internal project, use the alternative below.
2. Choose **Desktop app** as the OAuth application type. Review Google's terms and, if you agree, complete setup. Download the client JSON while the creation dialog is open. Store it privately.
3. Open [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com). Check the selected project at the top and enable the API in the same project as your client.
4. Return to Cuebook. Click **Choose client JSON & sign in**, select that JSON, sign in on Google's page and choose the correct channel. Keep your password, browser cookies and client file private.

### Existing Cloud project or a different sign-in account

Enable the API above. In [Google Auth Platform](https://console.cloud.google.com/auth/overview), configure the app name, contact details and audience. For an external app in testing, add the signing-in Google account under **Audience → Test users**. Include **https://www.googleapis.com/auth/youtube.force-ssl** under **Data Access** if required. Create a **Desktop app** OAuth client under [Clients](https://console.cloud.google.com/auth/clients) and download its JSON. Complete step 4 above. A web client, service-account file or API key will not work.

**Review the permission before signing in.** Google's caption download method requires permission to edit captions. The requested YouTube scope also permits edits and deletion. Cuebook makes only GET requests to the YouTube Data API. Its only outbound POST requests are for Google's OAuth token exchange and refresh. You can use the offline importer without granting any Google access.

## Export and resume

- **Check the channel name and count.** A scan reads every page of the uploads playlist that YouTube returns for the selected channel. It saves links immediately, including accessible private and unlisted uploads. Videos missing from that playlist, including some drafts, cannot be included. If the channel is wrong, disconnect and reconnect.
- **Export captions** downloads all available published tracks by default. This includes automatic captions when YouTube exposes them for download. Draft, failed and still-processing tracks are skipped. A video without available subtitles retains its link. Cuebook does not generate speech transcripts from audio.
- **One track per video** reduces downloads. An optional language code such as en or es sets a preference. Full tracks take priority over forced captions, then the selected language and then human-provided tracks over automatic ones. If there is no match, Cuebook takes an available track. It never requests translations.
- **Pause** stops before the next request. **Resume export** skips saved tracks. After closing the program, launch the same folder, reconnect and select the same track preference before resuming. Keep the Exports and .cuebook folders together. Run one copy at a time.
- **Refresh links** updates channel membership and titles. **Retry missing** checks videos that had no published captions or errors and continues any outstanding work. **Refresh all tracks** relists every video and downloads new or updated tracks. Refreshes can replace a generated file when its track changes. Keep personal edits in separate files.
- **Quit** stops the local server. Closing just the browser tab leaves it running in the terminal. To fully disconnect, you can also [remove the Google connection](https://myaccount.google.com/connections).

## Find the files

Click **Open output folder**. Online files are under **Exports/Channel-…**. Offline imports are under **Exports/Local**.

| File | Contents |
| --- | --- |
| Index.md | Readable list of videos with links to the video, Markdown and SRT files |
| links.csv | One row per video, with its URL, ID, title, date, visibility, status, cue count and filenames |
| v-….md | Numbered captions with millisecond start and end times. Open in a Markdown viewer to click start times. |
| v-….srt | Timed, numbered subtitle text for video players and editors |

Channel filenames use the video ID, language and a short track identifier so repeated titles stay separate. YouTube jump links use whole seconds rounded down. The displayed times retain milliseconds. Text formatting is normalized, so the files are intended for reading and playback. These are caption-level timings, which may cover multiple words.

## Quota and large exports

The default local budget is 10,000 units per Pacific day. Set a lower budget before signing in if other apps share your project. A scan uses one unit for the channel and one per page of up to 50 uploads. Listing captions costs 50 per video, plus 200 for each track downloaded. A fresh first-day export can typically complete 39 single-track videos with the default budget. Additional tracks use more units. The meter estimates only this copy's requests and may count a failed connection conservatively. Google's actual quota applies.

When the next request would exceed the local budget or Google reports exhausted quota, Cuebook saves progress and waits for midnight Pacific time. Leave the computer awake, connected and the app running for automatic resume. If authorization expires, reconnect. For an external project in testing, authorization can expire after seven days. A network or short-term rate error pauses work until you resume it. Keep links.csv closed in spreadsheet editors while the export is running so that updates can be written.

## Convert local files without API quota

Select **Local files**. Drop one or more UTF-8 SRT, VTT or SBV files into the box. For one file, enter its YouTube URL if you want clickable timestamps. For a batch, include an 11-character YouTube ID in square brackets in each filename, for example **Coast [Abc123-X_yZ].en.srt**. A filename that starts with the ID alone before its first dot also works. Files without an ID keep the exact timestamps as text. Each local import must fit within a 32 MB request including JSON overhead. The same limit applies to each caption download.

You can also [download a caption file from YouTube Studio](https://support.google.com/youtube/answer/2734705?hl=en) if a track is available there but unavailable through the API.

## Privacy and checks

The app listens on 127.0.0.1 only. It uses the system browser, a one-time OAuth state and PKCE. It does not save tokens or copy the credential JSON to disk. Your downloaded credential file remains where you put it. The local .cuebook folder stores quota estimates and progress including titles, IDs and track metadata. Exports may contain private content. Keep these folders out of shared or synced locations unless you intend to share them. After quitting, you can delete the generated folders to remove local data. Removing the progress folder also removes resume information. The program never deletes videos or existing exports when a video disappears from the channel.

Run **python3 test_cuebook.py** or **py -3 test_cuebook.py** from the Cuebook folder for offline tests. The tests simulate Google responses and use temporary local files. Live results depend on your account and on which caption tracks YouTube makes available.

[Google setup](https://support.google.com/cloud/answer/15544987) · [Desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) · [Uploads playlist](https://developers.google.com/youtube/data/guides/implementation/videos) · [Caption downloads](https://developers.google.com/youtube/data/reference/rest/v3/captions/download) · [Quota calculator](https://developers.google.com/youtube/data/determine_quota_cost) · [YouTube Terms](https://www.youtube.com/t/terms) · [Google Privacy](https://policies.google.com/privacy)
