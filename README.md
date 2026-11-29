# abs-client

A small [Audiobookshelf](https://www.audiobookshelf.org/) client written in Python (standard library only), for the Nokia N900 and for a PC.
A touch window (`abs-hildon`, "Audiobooks" in the menu) and a terminal client (`abs-cli`), both on the same `absclient` package.

## The window (Audiobooks)

Menu entry **Audiobooks** (or `abs-hildon`). The first start asks for the server address (the one of the web page), the user and the password; only the token is kept.
At the top: the library (a list of the libraries that hold books), the search field and **Search**. The list shows the covers, the title, the author, the length and
how much you have listened (**√** marks a book that is on the card). Every view is a window on the native Hildon **window stack** (the Back arrow in the title bar returns): the details of a book (**Listen**, **Download** or **Remove from the card**), the lists *Continue listening* and *Books on the card*, the chapters, the sleep timer and the player.
While a book is on, the **player** opens in a window of its own with big touch buttons (the thumb height of Hildon, one plate each): the previous and next chapter, -30 s, Pause, +30 s, the list of **Chapters**, the **Sleep timer** and Stop; a slider shows the position (drag to seek). Back closes the window and the book goes on (a slim bar at the bottom of the list shows it and the Player button opens it again). A book without chapters uses its files as chapters.

The **sleep timer** (10 minutes to 1 h 30 min, or the end of the chapter) pauses the book and reports the position to the server at once; the remaining time is shown in the bar and in the player. The title bar menu has
*Continue listening*, *Books on the card*, *All books*, *Stop downloads*, *Sign in*. Downloads go one at a time; the position goes back to the server every minute and when you stop.
Where the metadata is kept: `book.json` in the folder of each downloaded book (title, author, narrator, series, description, chapters, files), next to the cover.
Podcast libraries work: a podcast opens its list of episodes (the list opens at the one to go on with), and a podcast is listened to like a book whose **chapters are the episodes**: when one ends the next one goes on, the player has the buttons and the list of episodes, a slider over the whole podcast and one over the episode, the position is kept per episode and the next one is downloaded while you listen. Menu > Episode order sets oldest first (default, like chapters) or newest first; the order of the list is the order of listening. Listening to a card book while the server is out of reach is not done yet.

## The terminal
```bash
abs-cli login http://server:13378/audiobookshelf USER    # the address of the web interface; asks for the password
abs-cli libs                  # the libraries, numbered
abs-cli use 2                 # switch the library the other commands use (number, name or id)
abs-cli ls -n 20 -p 1         # list (page 1); -l NAME works for one command only
abs-cli search potter
abs-cli continue              # what you are listening to
abs-cli info 3                # a number from the last list, or an id
abs-cli play 3                # plays; the position goes back to the server
abs-cli download 3            # the whole book to the card, for later without the network
abs-cli downloads             # the books on the card (rm N deletes one)
```

Keys while playing: space pause, left/right -/+30 s, `,` `.` -/+10 s, up/down -/+5 min, `q` quit.

- The token is kept in `~/.config/abs-client/config.json` (mode 600); the password is never stored. `ABS_PASSWORD` can give it for a script.
- A book of several files is one book with one position. The position is reported every minute and at the end; the time you really
  listened (pauses do not count) is reported too.
- **Players.** On the phone: **cmus** (run in a `screen`, driven by `cmus-remote`; its ffmpeg has no network protocols, so the files of the book are first
  downloaded to the card, the next one while you listen). On a PC: `--player mplayer` streams from the server. `--player none` plays nothing and only
  moves the clock (to try the sync). The stock mplayer of the N900 crashes at start (SIGSEGV), so it is not used there.
- **The card.** Files go to `~/MyDocs/Audiobooks/<author>/<title>/` (`01 - name.mp3`, `cover.jpg`, `book.json`): visible in the file manager, playable
  by any other player. An interrupted download is continued. The folder can be changed with `audiobooks_dir` in the config file.
- The volume is the one of the phone (the volume item of the status menu): cmus is started with the PulseAudio restore id of the role `x-maemo`, like nplay
  (cmus itself gives its stream the role `music`, which has a volume of its own).
- Podcasts: no download of new episodes from the feed (the server does that); the terminal client plays one episode at a time.

## Install

- **PC:** `pip install .` (or `pipx install .`) in this directory; `mplayer` (streaming) or `cmus` and `screen` are needed for sound.
- **N900:** the package `abs-client` (`apt-get install abs-client`); it depends on `python3.11`, `cmus` and `screen`. Build: `make -C apps/abs-client deb`.

## Tests

`python3 -m unittest discover -s tests` runs the checks against a fake server (fictional books) and a fake mplayer and a fake cmus-remote.
`make -C apps/abs-client test` runs them on the phone, together with a check of the real cmus (a quiet tone, position, seek, pause).
