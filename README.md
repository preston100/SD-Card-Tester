<p align="center"><img src="icon.png" width="128" alt="SD Card Tester icon"></p>

<h1 align="center">SD Card Tester</h1>

I wanted a simple, free way to test SD cards, no strings attached. So this one has:

- no sign-up
- no Wi-Fi or internet connection
- no unnecessary updates
- no ads, no tracking, no paid version

Plug in a card, press **Start test**, and it tells you:

- **How fast it is:** read, write, steady write (the one that matters for video) and small random reads and writes.
- **What it's good for:** photos, RAW, 1080p, 4K and 8K video, dash cams, drones, Nintendo Switch, Raspberry Pi.
- **How much it really holds:** the full test exposes fake cards that claim more space than they have.
- **Whether it's working:** everything written is read back and compared.

It can also **format** a card to clear it, after asking you to confirm which one.

## Download

Get it from [Releases](https://github.com/preston100/SD-Card-Tester/releases/latest).

**Mac** (macOS 12 or later, Apple silicon and Intel): open the `.dmg` and drag the app to Applications. The app isn't
signed with a paid Apple certificate, so the first time you open it macOS will block it. Go to System Settings ›
Privacy & Security, scroll down and click **Open Anyway**. Allow access to removable volumes when asked.

**Windows** (64-bit Windows 11, or Windows 10 with Microsoft Edge WebView2): download the `.exe` and open it, there's
nothing to install. The app isn't signed with a paid certificate, so Windows may warn you the first time. Click
**More info**, then **Run anyway**. Windows asks for permission if you format a card.

## Is it safe for my files?

Testing never opens, changes or deletes your files. It writes its own test files into free space, checks them, then
deletes only those. Still, back up anything important first: a fake or failing card can lose files whenever
*anything* is written to it.

Formatting does erase the card. That's the point of it. It is only offered for removable cards and sticks, never for
your computer's own drive or an external hard drive.

## Good to know

- **Quick** checks about 540 MB and usually takes a minute or two. **Full** checks all the free space and can take hours.
- A slow card reader makes a fast card look slow. Try another reader before blaming the card.
- Formatting uses FAT32 up to 32 GB and exFAT above that, which is what cameras expect.

## Build it yourself

With Python 3.13 or later:

```
pip install -r requirements.txt
pyinstaller SDCardTester.spec
```

The app appears in `dist`.

## License

[MIT](LICENSE)
