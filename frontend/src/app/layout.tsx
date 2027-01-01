import type { Metadata } from 'next';
import { Outfit } from 'next/font/google';
import './globals.css';
import { ToastProvider } from './components/Toast';

const outfit = Outfit({ 
  subsets: ['latin'],
  display: 'swap',
});

export const metadata: Metadata = {
  title: 'YouTube Research Toolkit',
  description: 'YouTube Competitor Analysis Tool',
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ja" className={outfit.className}>
      <body>
        <ToastProvider>{children}</ToastProvider>
      </body>
    </html>
  );
}
