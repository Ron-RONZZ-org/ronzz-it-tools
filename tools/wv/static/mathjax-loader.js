/*
 * MathJax loader for wview — mirrors the instance's SimpleMathJax config
 * (ronzz-wikibase dev/config/Extensions.php + resources/ext.SimpleMathJax.js)
 * so local previews typeset TeX exactly like the wiki.
 *
 * The MathJax tree itself is installed by tools/install-mathjax.sh into
 * tools/wv/vendor/mathjax/ and served from the wview loopback server under
 * /__static/mathjax/ — never a CDN at runtime.
 */
(function () {
	'use strict';

	window.MathJax = {
		output: {
			// The installer puts the NewCM font data under vendor/mathjax/fonts.
			font: 'mathjax-newcm',
			fontPath: '/__static/mathjax/fonts'
		},
		tex: {
			// $…$ in prose, plus the [math]…[/math] markers the <math> tag hook
			// emits (SimpleMathJaxHooks::renderTex).
			inlineMath: [['$', '$'], ['[math]', '[/math]']],
			displayMath: [['$$', '$$']],
			processEnvironments: true,
			processRefs: true,
			processEscapes: true,
			tags: 'ams',
			packages: { '[+]': ['autoload', 'mhchem'] },
			macros: {
				AA: '{\u00c5}',
				alef: '{\\aleph}',
				alefsym: '{\\aleph}',
				Alpha: '{\\mathrm{A}}',
				and: '{\\land}',
				ang: '{\\angle}',
				Bbb: '{\\mathbb}',
				Beta: '{\\mathrm{B}}',
				bold: '{\\mathbf}',
				bull: '{\\bullet}',
				C: '{\\mathbb{C}}',
				Chi: '{\\mathrm{X}}',
				clubs: '{\\clubsuit}',
				cnums: '{\\mathbb{C}}',
				Complex: '{\\mathbb{C}}',
				coppa: '{\\u03D9}',
				Coppa: '{\\u03D8}',
				Dagger: '{\\ddagger}',
				Digamma: '{\\u03DC}',
				darr: '{\\downarrow}',
				dArr: '{\\Downarrow}',
				Darr: '{\\Downarrow}',
				dashint: '{\\unicodeInt{x2A0D}}',
				ddashint: '{\\unicodeInt{x2A0E}}',
				diamonds: '{\\diamondsuit}',
				empty: '{\\emptyset}',
				Epsilon: '{\\mathrm{E}}',
				Eta: '{\\mathrm{H}}',
				euro: '{\u20AC}',
				exist: '{\\exists}',
				geneuro: '{\u20AC}',
				geneuronarrow: '{\u20AC}',
				geneurowide: '{\u20AC}',
				H: '{\\mathbb{H}}',
				hAar: '{\\Leftrightarrow}',
				harr: '{\\leftrightarrow}',
				Harr: '{\\Leftrightarrow}',
				hearts: '{\\heartsuit}',
				image: '{\\Im}',
				infin: '{\\infty}',
				Iota: '{\\mathrm{I}}',
				isin: '{\\in}',
				Kappa: '{\\mathrm{K}}',
				koppa: '{\\u03DF}',
				Koppa: '{\\u03DE}',
				lang: '{\\langle}',
				larr: '{\\leftarrow}',
				Larr: '{\\Leftarrow}',
				lArr: '{\\Leftarrow}',
				lrarr: '{\\leftrightarrow}',
				Lrarr: '{\\Leftrightarrow}',
				lrArr: '{\\Leftrightarrow}',
				Mu: '{\\mathrm{M}}',
				N: '{\\mathbb{N}}',
				natnums: '{\\mathbb{N}}',
				Nu: '{\\mathrm{N}}',
				O: '{\\emptyset}',
				oiint: '{\\unicodeInt{x222F}}',
				oiiint: '{\\unicodeInt{x2230}}',
				ointctrclockwise: '{\\unicodeInt{x2233}}',
				officialeuro: '{\u20AC}',
				Omicron: '{\\mathrm{O}}',
				or: '{\\lor}',
				P: '{\u00B6}',
				pagecolor: ['', 1],
				part: '{\\partial}',
				plusmn: '{\\pm}',
				Q: '{\\mathbb{Q}}',
				R: '{\\mathbb{R}}',
				rang: '{\\rangle}',
				rarr: '{\\rightarrow}',
				Rarr: '{\\Rightarrow}',
				rArr: '{\\Rightarrow}',
				real: '{\\Re}',
				reals: '{\\mathbb{R}}',
				Reals: '{\\mathbb{R}}',
				Rho: '{\\mathrm{P}}',
				sdot: '{\\cdot}',
				sampi: '{\u03E1}',
				Sampi: '{\u03E0}',
				sect: '{\\S}',
				spades: '{\\spadesuit}',
				stigma: '{\u03DB}',
				Stigma: '{\\u03DA}',
				sub: '{\\subset}',
				sube: '{\\subseteq}',
				supe: '{\\supseteq}',
				Tau: '{\\mathrm{T}}',
				textvisiblespace: '{\u2423}',
				thetasym: '{\\vartheta}',
				uarr: '{\\uparrow}',
				uArr: '{\\Uparrow}',
				Uarr: '{\\Uparrow}',
				unicodeInt: ['{\\mathop{\\vcenter{\\mathchoice{\\huge\\unicode{#1}\\,}{\\unicode{#1}}{\\unicode{#1}}{\\unicode{#1}}}\\,}\\nolimits}', 1],
				varcoppa: '{\u03D9}',
				varstigma: '{\u03DB}',
				varointclockwise: '{\\unicodeInt{x2232}}',
				vline: ['{\\smash{\\large\\lvert #1}', 0],
				weierp: '{\\wp}',
				Z: '{\\mathbb{Z}}',
				Zeta: '{\\mathrm{Z}}'
			},
			environments: {
				displaymjx: ['', '']
			}
		},
		options: {
			enableMenu: true,
			menuOptions: {
				settings: {
					enrich: true,
					speech: false,
					braille: false,
					assistiveMml: true
				}
			},
			ignoreHtmlClass: 'mathjax_ignore|comment|diff-(context|addedline|deletedline)',
			processHtmlClass: 'mathjax_process|smj-container'
		},
		chtml: {
			scale: 1,
			displayAlign: 'center'
		},
		loader: {
			load: ['ui/safe', '[tex]/autoload', '[tex]/mhchem']
		},
		startup: {
			pageReady: function () {
				return MathJax.startup.defaultPageReady().then(function () {
					// SimpleMathJax renders <math>/<chem> spans at opacity .5 until
					// MathJax has typeset them.
					document.querySelectorAll('span.smj-container').forEach(function (span) {
						span.style.opacity = '1';
					});
				});
			}
		}
	};

	var script = document.createElement('script');
	script.src = '/__static/mathjax/tex-chtml.js';
	script.async = true;
	document.head.appendChild(script);
})();
