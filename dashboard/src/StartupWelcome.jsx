import {useEffect, useState} from 'react';
import {Leaf, Sprout} from 'lucide-react';

const CHARACTER_MS = 150;
const EXIT_MS = 260;

export default function StartupWelcome({darkMode, greeting, message, onComplete}) {
  const [visibleText, setVisibleText] = useState('');
  const duration = (message.length + 2) * CHARACTER_MS + 1000;
  const scanProgress = message.length ? visibleText.length / message.length : 1;

  useEffect(() => {
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      setVisibleText(message);
      const finish = setTimeout(onComplete, 900);
      return () => clearTimeout(finish);
    }

    let characters = 0;
    const typing = setInterval(() => {
      characters += 1;
      setVisibleText(message.slice(0, characters));
      if (characters >= message.length) clearInterval(typing);
    }, CHARACTER_MS);
    const finish = setTimeout(onComplete, duration);
    return () => {
      clearInterval(typing);
      clearTimeout(finish);
    };
  }, [message, duration, onComplete]);

  const background = darkMode
    ? 'bg-gradient-to-br from-gray-900 via-gray-800 to-emerald-950'
    : 'bg-gradient-to-br from-emerald-50 via-green-100 to-emerald-200';
  const accent = darkMode ? 'text-green-400' : 'text-green-700';
  const sproutColor = darkMode ? 'text-green-400' : 'text-green-600';

  return (
    <main className={`fixed inset-0 ${background} flex items-center justify-center px-6`}>
      <div className="welcome-exit max-w-5xl text-center"
        style={{animationDuration: EXIT_MS + 'ms', animationDelay: (duration - EXIT_MS) + 'ms'}}>
        <div className="relative mb-8 flex items-center justify-center gap-2 sm:gap-4">
          <span aria-hidden="true" className={`hidden text-4xl sm:inline lg:text-6xl ${accent}`}>✦</span>
          <h1 id="startup-title" aria-label={greeting + ' ' + message}
            className={`text-3xl font-light tracking-wide sm:text-5xl lg:text-6xl ${darkMode ? 'text-green-300' : 'text-emerald-950'}`}>
            {greeting} <span className="font-semibold">{visibleText}</span>
            <span aria-hidden="true" className="motion-safe:animate-pulse motion-reduce:hidden">|</span>
          </h1>
          <span aria-hidden="true" className={`hidden text-4xl sm:inline lg:text-6xl ${accent}`}>✦</span>
          <div aria-hidden="true" className={`absolute -bottom-4 left-1/2 h-0.5 w-32 -translate-x-1/2 overflow-hidden rounded-full motion-reduce:hidden ${darkMode ? 'bg-emerald-300/20' : 'bg-emerald-700/20'}`}>
            <div className="h-full origin-left rounded-full bg-gradient-to-r from-emerald-700 to-emerald-400 transition-transform duration-150 ease-out"
              style={{transform: 'scaleX(' + scanProgress + ')'}} />
          </div>
        </div>
        <div aria-hidden="true" className="flex justify-center gap-2">
          <Sprout className={`h-8 w-8 motion-safe:animate-bounce ${sproutColor}`} />
          <Leaf className={`h-8 w-8 motion-safe:animate-bounce ${sproutColor}`} style={{animationDelay:'200ms'}} />
          <Sprout className={`h-8 w-8 motion-safe:animate-bounce ${sproutColor}`} style={{animationDelay:'400ms'}} />
        </div>
      </div>
    </main>
  );
}
