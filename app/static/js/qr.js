(function (global) {
  'use strict';

  // ISO/IEC 18004 QR Code SVG Generator (Byte mode, ECC Level M, Versions 1..10)
  const ECC_M_TABLE = [
    null,
    { size: 21, total: 26, ecPerBlock: 10, blocks: [[1, 16]], align: [] },
    { size: 25, total: 44, ecPerBlock: 16, blocks: [[1, 28]], align: [6, 18] },
    { size: 29, total: 70, ecPerBlock: 26, blocks: [[1, 44]], align: [6, 22] },
    { size: 33, total: 100, ecPerBlock: 18, blocks: [[2, 32]], align: [6, 26] },
    { size: 37, total: 134, ecPerBlock: 24, blocks: [[2, 43]], align: [6, 30] },
    { size: 41, total: 172, ecPerBlock: 16, blocks: [[4, 27]], align: [6, 34] },
    { size: 45, total: 196, ecPerBlock: 18, blocks: [[4, 31]], align: [6, 22, 38] },
    { size: 49, total: 242, ecPerBlock: 22, blocks: [[2, 38], [2, 39]], align: [6, 24, 42] },
    { size: 53, total: 292, ecPerBlock: 22, blocks: [[3, 36], [2, 37]], align: [6, 26, 46] },
    { size: 57, total: 346, ecPerBlock: 26, blocks: [[4, 43], [1, 44]], align: [6, 28, 50] },
  ];

  function gfMul(x, y) {
    let z = 0;
    for (let i = 7; i >= 0; i--) {
      z = (z << 1) ^ ((z >>> 7) * 0x11D);
      z ^= ((y >>> i) & 1) * x;
    }
    return z;
  }

  function rsDivisor(degree) {
    const result = new Uint8Array(degree);
    result[degree - 1] = 1;
    let root = 1;
    for (let i = 0; i < degree; i++) {
      for (let j = 0; j < degree; j++) {
        result[j] = gfMul(result[j], root);
        if (j + 1 < degree) result[j] ^= result[j + 1];
      }
      root = gfMul(root, 0x02);
    }
    return result;
  }

  function rsRemainder(data, divisor) {
    const result = new Uint8Array(divisor.length);
    for (let i = 0; i < data.length; i++) {
      const factor = data[i] ^ result[0];
      result.copyWithin(0, 1);
      result[result.length - 1] = 0;
      for (let j = 0; j < divisor.length; j++) {
        result[j] ^= gfMul(divisor[j], factor);
      }
    }
    return result;
  }

  function encodeUtf8(text) {
    if (typeof TextEncoder !== 'undefined') {
      return Array.from(new TextEncoder().encode(text));
    }
    const encoded = unescape(encodeURIComponent(text));
    const bytes = [];
    for (let i = 0; i < encoded.length; i++) bytes.push(encoded.charCodeAt(i));
    return bytes;
  }

  function chooseVersion(byteLen) {
    for (let v = 1; v < ECC_M_TABLE.length; v++) {
      const spec = ECC_M_TABLE[v];
      const dataCodewords = spec.blocks.reduce((sum, [count, len]) => sum + count * len, 0);
      const headerBits = 4 + (v >= 10 ? 16 : 8);
      if (headerBits + byteLen * 8 <= dataCodewords * 8) {
        return { version: v, spec, dataCodewords };
      }
    }
    return null;
  }

  function appendBits(bitArr, val, len) {
    for (let i = len - 1; i >= 0; i--) {
      bitArr.push((val >>> i) & 1);
    }
  }

  function buildCodewords(bytes, version, dataCodewords, spec) {
    const bits = [];
    appendBits(bits, 0b0100, 4); // Byte mode
    appendBits(bits, bytes.length, version >= 10 ? 16 : 8);
    for (let i = 0; i < bytes.length; i++) appendBits(bits, bytes[i], 8);

    const capacityBits = dataCodewords * 8;
    const terminatorLen = Math.min(4, capacityBits - bits.length);
    appendBits(bits, 0, terminatorLen);
    while (bits.length % 8 !== 0) bits.push(0);

    const padBytes = [0xEC, 0x11];
    let padIdx = 0;
    while (bits.length < capacityBits) {
      appendBits(bits, padBytes[padIdx % 2], 8);
      padIdx++;
    }

    const dataBytes = new Uint8Array(dataCodewords);
    for (let i = 0; i < dataCodewords; i++) {
      let b = 0;
      for (let bit = 0; bit < 8; bit++) {
        b = (b << 1) | bits[i * 8 + bit];
      }
      dataBytes[i] = b;
    }

    const divisor = rsDivisor(spec.ecPerBlock);
    const dataBlocks = [];
    const ecBlocks = [];
    let offset = 0;
    for (const [count, len] of spec.blocks) {
      for (let c = 0; c < count; c++) {
        const block = dataBytes.subarray(offset, offset + len);
        offset += len;
        dataBlocks.push(block);
        ecBlocks.push(rsRemainder(block, divisor));
      }
    }

    const result = [];
    const maxDataLen = Math.max(...dataBlocks.map(b => b.length));
    for (let i = 0; i < maxDataLen; i++) {
      for (let b = 0; b < dataBlocks.length; b++) {
        if (i < dataBlocks[b].length) result.push(dataBlocks[b][i]);
      }
    }
    for (let i = 0; i < spec.ecPerBlock; i++) {
      for (let b = 0; b < ecBlocks.length; b++) {
        result.push(ecBlocks[b][i]);
      }
    }
    return result;
  }

  function createMatrix(version, spec, codewords) {
    const size = spec.size;
    const modules = Array.from({ length: size }, () => new Int8Array(size)); // 0/1
    const isFunction = Array.from({ length: size }, () => new Uint8Array(size));

    function setFunc(x, y, val) {
      modules[y][x] = val ? 1 : 0;
      isFunction[y][x] = 1;
    }

    function drawFinder(cx, cy) {
      for (let dy = -4; dy <= 4; dy++) {
        for (let dx = -4; dx <= 4; dx++) {
          const x = cx + dx;
          const y = cy + dy;
          if (x < 0 || x >= size || y < 0 || y >= size) continue;
          const dist = Math.max(Math.abs(dx), Math.abs(dy));
          setFunc(x, y, dist !== 2 && dist !== 4);
        }
      }
    }

    function drawAlignment(cx, cy) {
      for (let dy = -2; dy <= 2; dy++) {
        for (let dx = -2; dx <= 2; dx++) {
          setFunc(cx + dx, cy + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
        }
      }
    }

    // Timing patterns
    for (let i = 0; i < size; i++) {
      setFunc(6, i, i % 2 === 0);
      setFunc(i, 6, i % 2 === 0);
    }

    // Finder patterns
    drawFinder(3, 3);
    drawFinder(size - 4, 3);
    drawFinder(3, size - 4);

    // Alignment patterns
    const pos = spec.align;
    for (let i = 0; i < pos.length; i++) {
      for (let j = 0; j < pos.length; j++) {
        if ((i === 0 && j === 0) || (i === 0 && j === pos.length - 1) || (i === pos.length - 1 && j === 0)) continue;
        drawAlignment(pos[i], pos[j]);
      }
    }

    // Reserve format info + dark module
    for (let i = 0; i <= 5; i++) {
      setFunc(8, i, 0);
      setFunc(i, 8, 0);
    }
    setFunc(8, 7, 0);
    setFunc(8, 8, 0);
    setFunc(7, 8, 0);
    for (let i = 0; i < 8; i++) {
      setFunc(size - 1 - i, 8, 0);
      if (i < 7) setFunc(8, size - 1 - i, 0);
    }
    setFunc(8, size - 8, 1);

    // Version info for v >= 7
    if (version >= 7) {
      let rem = version;
      for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1F25);
      const bits = (version << 12) | rem;
      for (let i = 0; i < 18; i++) {
        const bit = (bits >>> i) & 1;
        const a = size - 11 + (i % 3);
        const b = Math.floor(i / 3);
        setFunc(a, b, bit);
        setFunc(b, a, bit);
      }
    }

    // Place data codewords in zigzag
    let bitIdx = 0;
    const totalBits = codewords.length * 8;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let vert = 0; vert < size; vert++) {
        for (let j = 0; j < 2; j++) {
          const x = right - j;
          const upward = ((right + 1) & 2) === 0;
          const y = upward ? size - 1 - vert : vert;
          if (!isFunction[y][x] && bitIdx < totalBits) {
            const cw = codewords[bitIdx >>> 3];
            modules[y][x] = (cw >>> (7 - (bitIdx & 7))) & 1;
            bitIdx++;
          }
        }
      }
    }

    // Choose best mask (0..7)
    let bestMask = 0;
    let bestPenalty = Infinity;
    for (let mask = 0; mask < 8; mask++) {
      applyMask(modules, isFunction, size, mask);
      drawFormatBits(modules, size, mask);
      const penalty = calcPenalty(modules, size);
      if (penalty < bestPenalty) {
        bestPenalty = penalty;
        bestMask = mask;
      }
      applyMask(modules, isFunction, size, mask);
    }

    applyMask(modules, isFunction, size, bestMask);
    drawFormatBits(modules, size, bestMask);
    return modules;
  }

  function maskBit(mask, x, y) {
    switch (mask) {
      case 0: return (x + y) % 2 === 0;
      case 1: return y % 2 === 0;
      case 2: return x % 3 === 0;
      case 3: return (x + y) % 3 === 0;
      case 4: return (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0;
      case 5: return ((x * y) % 2 + (x * y) % 3) === 0;
      case 6: return (((x * y) % 2 + (x * y) % 3) % 2) === 0;
      case 7: return (((x + y) % 2 + (x * y) % 3) % 2) === 0;
    }
    return false;
  }

  function applyMask(modules, isFunction, size, mask) {
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        if (!isFunction[y][x] && maskBit(mask, x, y)) {
          modules[y][x] ^= 1;
        }
      }
    }
  }

  function drawFormatBits(modules, size, mask) {
    // ECC Level M = 00
    const data = (0b00 << 3) | mask;
    let rem = data;
    for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    const bits = ((data << 10) | rem) ^ 0x5412;

    for (let i = 0; i <= 5; i++) modules[i][8] = (bits >>> i) & 1;
    modules[7][8] = (bits >>> 6) & 1;
    modules[8][8] = (bits >>> 7) & 1;
    modules[8][7] = (bits >>> 8) & 1;
    for (let i = 9; i < 15; i++) modules[8][14 - i] = (bits >>> i) & 1;

    for (let i = 0; i < 8; i++) modules[8][size - 1 - i] = (bits >>> i) & 1;
    for (let i = 8; i < 15; i++) modules[size - 15 + i][8] = (bits >>> i) & 1;
    modules[size - 8][8] = 1;
  }

  function calcPenalty(modules, size) {
    let penalty = 0;
    // Rule 1: adjacent same-color modules
    for (let y = 0; y < size; y++) {
      let runColor = modules[y][0];
      let runLen = 1;
      for (let x = 1; x < size; x++) {
        if (modules[y][x] === runColor) {
          runLen++;
          if (runLen === 5) penalty += 3;
          else if (runLen > 5) penalty += 1;
        } else {
          runColor = modules[y][x];
          runLen = 1;
        }
      }
    }
    for (let x = 0; x < size; x++) {
      let runColor = modules[0][x];
      let runLen = 1;
      for (let y = 1; y < size; y++) {
        if (modules[y][x] === runColor) {
          runLen++;
          if (runLen === 5) penalty += 3;
          else if (runLen > 5) penalty += 1;
        } else {
          runColor = modules[y][x];
          runLen = 1;
        }
      }
    }
    // Rule 2: 2x2 blocks
    for (let y = 0; y < size - 1; y++) {
      for (let x = 0; x < size - 1; x++) {
        const c = modules[y][x];
        if (c === modules[y][x + 1] && c === modules[y + 1][x] && c === modules[y + 1][x + 1]) {
          penalty += 3;
        }
      }
    }
    // Rule 3: 1:1:3:1:1 finder-like patterns
    const p1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0];
    const p2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1];
    for (let y = 0; y < size; y++) {
      for (let x = 0; x <= size - 11; x++) {
        let m1 = true, m2 = true;
        for (let k = 0; k < 11; k++) {
          if (modules[y][x + k] !== p1[k]) m1 = false;
          if (modules[y][x + k] !== p2[k]) m2 = false;
        }
        if (m1 || m2) penalty += 40;
      }
    }
    for (let x = 0; x < size; x++) {
      for (let y = 0; y <= size - 11; y++) {
        let m1 = true, m2 = true;
        for (let k = 0; k < 11; k++) {
          if (modules[y + k][x] !== p1[k]) m1 = false;
          if (modules[y + k][x] !== p2[k]) m2 = false;
        }
        if (m1 || m2) penalty += 40;
      }
    }
    // Rule 4: dark module balance
    let dark = 0;
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) dark += modules[y][x];
    }
    const pct = (dark * 100) / (size * size);
    const k = Math.floor(Math.abs(pct - 50) / 5);
    penalty += k * 10;
    return penalty;
  }

  function encodeMatrix(text) {
    const bytes = encodeUtf8(String(text || ''));
    const chosen = chooseVersion(bytes.length);
    if (!chosen) return null;
    const codewords = buildCodewords(bytes, chosen.version, chosen.dataCodewords, chosen.spec);
    return createMatrix(chosen.version, chosen.spec, codewords);
  }

  function renderSvg(text, options) {
    const opts = options || {};
    const size = opts.size || 180;
    const margin = opts.margin !== undefined ? opts.margin : 3;
    const matrix = encodeMatrix(text);
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    if (!matrix) {
      svg.setAttribute('width', String(size));
      svg.setAttribute('height', String(size));
      svg.setAttribute('viewBox', '0 0 100 100');
      const txt = document.createElementNS(ns, 'text');
      txt.setAttribute('x', '50');
      txt.setAttribute('y', '52');
      txt.setAttribute('text-anchor', 'middle');
      txt.setAttribute('font-size', '10');
      txt.textContent = 'QR занадто довгий';
      svg.appendChild(txt);
      return svg;
    }
    const dim = matrix.length;
    const full = dim + margin * 2;
    svg.setAttribute('width', String(size));
    svg.setAttribute('height', String(size));
    svg.setAttribute('viewBox', `0 0 ${full} ${full}`);
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'QR-код посилання на тест');
    svg.setAttribute('shape-rendering', 'crispEdges');

    const bg = document.createElementNS(ns, 'rect');
    bg.setAttribute('width', String(full));
    bg.setAttribute('height', String(full));
    bg.setAttribute('fill', '#ffffff');
    svg.appendChild(bg);

    let d = '';
    for (let y = 0; y < dim; y++) {
      for (let x = 0; x < dim; x++) {
        if (matrix[y][x]) {
          d += `M${x + margin},${y + margin}h1v1h-1z`;
        }
      }
    }
    const path = document.createElementNS(ns, 'path');
    path.setAttribute('d', d);
    path.setAttribute('fill', '#000000');
    svg.appendChild(path);
    return svg;
  }

  function openZoomModal({ code, url, title, subtitle }) {
    const modal = document.getElementById('qr-zoom-modal');
    if (!modal) return;
    const titleEl = document.getElementById('qr-zoom-title');
    const subtitleEl = document.getElementById('qr-zoom-subtitle');
    const wrapEl = document.getElementById('qr-zoom-svg-wrap');
    const codeEl = document.getElementById('qr-zoom-code-text');
    const urlInput = document.getElementById('qr-zoom-url-input');
    const copyBtn = document.getElementById('qr-zoom-copy-btn');
    const closeBtn = document.getElementById('qr-zoom-close');

    if (titleEl) titleEl.textContent = title || 'QR-код для входу учнів';
    if (subtitleEl) subtitleEl.textContent = subtitle || '';
    if (codeEl) codeEl.textContent = code || '';
    if (urlInput) urlInput.value = url || '';
    if (wrapEl) {
      wrapEl.replaceChildren();
      wrapEl.appendChild(renderSvg(url, { size: 280, margin: 3 }));
    }
    if (copyBtn) {
      copyBtn.onclick = () => {
        if (typeof copyTextSafely === 'function') {
          copyTextSafely(url, 'Посилання для учнів скопійовано');
        } else if (navigator.clipboard && window.isSecureContext) {
          navigator.clipboard.writeText(url);
        }
      };
    }
    if (closeBtn) {
      closeBtn.onclick = () => { modal.hidden = true; };
    }
    modal.onclick = (e) => {
      if (e.target === modal) modal.hidden = true;
    };
    modal.hidden = false;
  }

  global.SchoolTestQR = {
    encodeMatrix,
    renderSvg,
    openZoomModal,
  };
})(window);
