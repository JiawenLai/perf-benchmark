(() => {
    const terrain = document.querySelector('[data-valley-terrain]');
    const weather = document.querySelector('[data-valley-weather]');
    const land = terrain.getContext('2d');
    const air = weather.getContext('2d');
    if (!land || !air) return;

    const motion = matchMedia('(prefers-reduced-motion: reduce)');
    const valley = terrain.parentElement;
    const tones = {
        distant: ['#d2c9c1', '#ebe6e1'],
        middle: ['#c8bdb4', '#e0d8d1'],
        near: ['#b9aca2', '#dbd2ca'],
        meadow: ['rgba(190, 178, 167, 0)', '#d9cfc6', '#efebe6'],
        mist: ['rgba(252, 249, 246, .61)', 'rgba(247, 242, 237, .31)', 'rgba(240, 232, 225, 0)'],
        rain: ['rgba(110, 103, 99, .13)', 'rgba(110, 103, 99, .18)', 'rgba(124, 114, 107, .24)'],
        wind: ['rgba(146, 131, 121, 0)', 'rgba(146, 131, 121, .16)'],
        ridgeEdge: 'rgba(253, 249, 245, .32)',
        meadowTexture: 'rgba(104, 88, 76, .055)',
        rail: 'rgba(106, 95, 87, .16)',
        carriage: '#6d625b', roof: '#cec4bb', window: '#f0deaf',
        reflection: ['rgba(131, 116, 102, .19)', 'rgba(131, 116, 102, 0)'],
    };
    const ridges = [
        { heights: [.88, .72, .80, .76, .90, .84, .83, .67, .74, .63, .74], tone: tones.distant, seed: 8 },
        { heights: [.91, .84, .88, .92, .90, .92, .85, .81, .84, .75, .82], tone: tones.middle, seed: 21 },
        { heights: [.95, .92, .96, .98, .94, .91, .93, .87, .89, .83, .86], tone: tones.near, seed: 43 },
    ];
    const rain = [
        { length: 8, speed: 40, width: .52 },
        { length: 15, speed: 65, width: .64 },
        { length: 25, speed: 96, width: .8 },
    ];
    const wind = [
        { x: .08, y: .21, width: .66, phase: .7 },
        { x: .49, y: .43, width: .55, phase: 2.6 },
        { x: .24, y: .69, width: .77, phase: 4.2 },
    ];
    const mist = document.createElement('canvas');
    mist.width = 256;
    mist.height = 256;
    const mistBrush = mist.getContext('2d');
    const glow = mistBrush.createRadialGradient(128, 128, 0, 128, 128, 128);
    glow.addColorStop(0, tones.mist[0]);
    glow.addColorStop(.42, tones.mist[1]);
    glow.addColorStop(1, tones.mist[2]);
    mistBrush.fillStyle = glow;
    mistBrush.fillRect(0, 0, 256, 256);

    let width = 0;
    let height = 0;
    let dpr = 1;
    let rail = 0;
    let ridgeDepth = 0;
    let trainLength = 0;
    const train = document.createElement('canvas');
    const trainPaint = train.getContext('2d');
    let drops = [];
    let time = 0;
    let raf = 0;
    let last = 0;
    let visible = true;

    function generator(seed) {
        return () => {
            seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
            return seed / 4294967296;
        };
    }

    function gradient(context, top, bottom, colors) {
        const paint = context.createLinearGradient(0, top, 0, bottom);
        paint.addColorStop(0, colors[0]);
        paint.addColorStop(1, colors[1]);
        return paint;
    }

    function path(context, points, color) {
        context.beginPath();
        context.moveTo(...points[0]);
        for (const point of points.slice(1)) context.lineTo(...point);
        context.closePath();
        context.fillStyle = color;
        context.fill();
    }

    function landscapeY(proportion) {
        return rail - (1 - proportion) * ridgeDepth;
    }

    function drawRidge({ heights, tone, seed }) {
        const random = generator(seed);
        const points = heights.map((y, index) => [index / (heights.length - 1) * width, landscapeY(y)]);
        const ridge = new Path2D();
        ridge.moveTo(...points[0]);
        for (let index = 1; index < points.length; index++) {
            const [x, y] = points[index];
            const [previousX, previousY] = points[index - 1];
            const [, before] = points[Math.max(0, index - 2)];
            const [, after] = points[Math.min(points.length - 1, index + 1)];
            const spread = (x - previousX) / 3;
            const lift = (random() - .5) * ridgeDepth * .055;
            ridge.bezierCurveTo(previousX + spread, previousY + (y - before) / 6 + lift,
                x - spread, y - (after - previousY) / 6 + lift, x, y);
        }
        land.strokeStyle = tones.ridgeEdge;
        land.lineWidth = .65;
        land.stroke(ridge);
        ridge.lineTo(width, height);
        ridge.lineTo(0, height);
        ridge.closePath();
        land.fillStyle = gradient(land, landscapeY(.63), rail, tone);
        land.fill(ridge);
    }

    function drawLand() {
        land.clearRect(0, 0, width, height);
        ridges.forEach(drawRidge);
        land.drawImage(mist, -width * .16, landscapeY(.54), width * 1.12, ridgeDepth * .63);
        const meadow = land.createLinearGradient(0, rail - 6, 0, height);
        meadow.addColorStop(0, tones.meadow[0]);
        meadow.addColorStop(.26, tones.meadow[1]);
        meadow.addColorStop(1, tones.meadow[2]);
        land.fillStyle = meadow;
        land.fillRect(0, rail - 6, width, height - rail + 6);
        land.fillStyle = tones.rail;
        land.fillRect(0, rail, width, .65);
        const random = generator(32);
        land.fillStyle = tones.meadowTexture;
        for (let index = 0; index < 95; index++) {
            const x = random() * width;
            const y = rail + 8 + random() * (height - rail);
            land.fillRect(x, y, 3 + random() * 12, .6);
        }
    }

    function prepareTrain() {
        const scale = dpr * trainLength / 132;
        train.width = Math.ceil(132 * scale);
        train.height = Math.ceil(20 * scale);
        trainPaint.setTransform(scale, 0, 0, scale, 0, 0);
        const reflection = gradient(trainPaint, 10, 19, tones.reflection);
        for (let car = 0; car < 6; car++) {
            const x = car * 22;
            path(trainPaint, [[x, 10], [x, 5], [x + 3, 3.5], [x + 18, 3.5], [x + 21, 6], [x + 21, 10]], tones.carriage);
            trainPaint.fillStyle = tones.roof;
            trainPaint.fillRect(x + 3, 3.4, 15, .85);
            for (let index = 0; index < 5; index++) {
                const windowX = x + 2.8 + index * 3.5;
                trainPaint.fillStyle = tones.window;
                trainPaint.globalAlpha = (index + car * 3) % 7 === 4 ? .32 : .85;
                trainPaint.fillRect(windowX, 5.7, 2.05, 1.6);
                trainPaint.globalAlpha = 1;
                trainPaint.fillStyle = reflection;
                trainPaint.fillRect(windowX, 10, 2, 9);
            }
        }
    }

    function drawTrain() {
        const progress = ((time + 29) % 68) / 48;
        if (progress >= 1) return;
        const position = progress * (width + trainLength * 2) - trainLength;
        const spriteHeight = trainLength * 20 / 132;
        air.globalAlpha = .78 * Math.min(1, progress * 14, (1 - progress) * 13);
        air.drawImage(train, position, rail - spriteHeight / 2, trainLength, spriteHeight);
        air.globalAlpha = 1;
    }

    function drawWind({ x, y, width: span, phase }) {
        const start = (x + Math.sin(time * .05 + phase) * .12) * width;
        const end = start + width * span;
        const band = air.createLinearGradient(start, 0, end, 0);
        band.addColorStop(0, tones.wind[0]);
        band.addColorStop(.44, tones.wind[1]);
        band.addColorStop(1, tones.wind[0]);
        const level = y * height + Math.sin(time * .09 + phase) * 12;
        air.beginPath();
        air.moveTo(start, level + 6);
        air.bezierCurveTo(start + width * span * .27, level - 29, end - width * span * .28, level + 35, end, level - 10);
        air.lineWidth = .65;
        air.strokeStyle = band;
        air.stroke();
    }

    function drawWeather() {
        air.clearRect(0, 0, width, height);
        const drift = Math.sin(time * .07) * width * .12;
        const fogTop = landscapeY(.52);
        air.drawImage(mist, -width * .18 + drift, fogTop, width * 1.1, ridgeDepth * .66);
        air.drawImage(mist, width * .36 - drift * .7, landscapeY(.64), width * .82, ridgeDepth * .46);
        wind.forEach(drawWind);
        drawTrain();
        for (const [index, tier] of rain.entries()) {
            const tail = new Path2D();
            air.beginPath();
            for (const drop of drops[index]) {
                const distance = time * tier.speed * drop.speed;
                const x = (drop.x + distance * .17 + Math.sin(time * .19 + drop.speed) * 5) % (width + 96) - 48;
                const y = (drop.y + distance) % (height + 96) - 48;
                const length = tier.length * drop.speed;
                air.moveTo(x, y);
                air.lineTo(x - length * .09, y - length * .52);
                tail.moveTo(x - length * .09, y - length * .52);
                tail.lineTo(x - length * .17, y - length);
            }
            air.lineWidth = tier.width;
            air.lineCap = 'round';
            air.strokeStyle = tones.rain[index];
            air.stroke();
            air.globalAlpha = .34;
            air.stroke(tail);
            air.globalAlpha = 1;
        }
    }

    function resize() {
        const { clientWidth, clientHeight } = valley;
        if (!clientWidth || !clientHeight) return;
        const pixelRatio = Math.min(devicePixelRatio || 1, 2, Math.sqrt(6000000 / (clientWidth * clientHeight)));
        if (width === clientWidth && height === clientHeight && dpr === pixelRatio) return;
        width = clientWidth;
        height = clientHeight;
        dpr = pixelRatio;
        const weatherRatio = Math.min(dpr, 1.5);
        for (const [canvas, context, ratio] of [[terrain, land, dpr], [weather, air, weatherRatio]]) {
            canvas.width = Math.round(width * ratio);
            canvas.height = Math.round(height * ratio);
            context.setTransform(ratio, 0, 0, ratio, 0, 0);
        }
        const compact = width < 680;
        rail = Math.round(height * (compact ? .94 : .89));
        ridgeDepth = Math.min(height * (compact ? .30 : .49), compact ? 220 : 355);
        trainLength = Math.min(158, Math.max(42, width * .102));
        const random = generator(118);
        const density = Math.min(77, Math.max(14, Math.round(width * height / 18200)));
        drops = rain.map((_, index) => Array.from({ length: density - Math.floor(density * index * .25) }, () => ({
            x: 6 + random() * (width + 90), y: random() * (height + 96), speed: .76 + random() * .48,
        })));
        prepareTrain();
        drawLand();
        drawWeather();
        valley.dataset.painted = '';
    }

    function frame(timestamp) {
        time += last ? Math.min((timestamp - last) / 1000, .05) : 0;
        last = timestamp;
        drawWeather();
        raf = requestAnimationFrame(frame);
    }

    function updatePlayback() {
        const playing = !motion.matches && !document.hidden && visible;
        if (playing && !raf) raf = requestAnimationFrame(frame);
        if (!playing && raf) {
            cancelAnimationFrame(raf);
            raf = 0;
            last = 0;
        }
    }

    new ResizeObserver(resize).observe(valley);
    new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        updatePlayback();
    }).observe(valley);
    motion.addEventListener('change', updatePlayback);
    document.addEventListener('visibilitychange', updatePlayback);
    resize();
    updatePlayback();
})();
