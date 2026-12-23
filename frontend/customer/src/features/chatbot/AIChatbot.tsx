import { useState, useRef, useEffect } from 'react';
import { MessageSquare, X, Send, Bot, User } from 'lucide-react';
import { useLocation } from 'react-router-dom';
import { API_BASE_URL, getToken } from '@/services/api';

interface Message {
    id: string;
    role: 'bot' | 'user';
    content: string;
    timestamp: Date;
}

const INITIAL_MESSAGE: Message = {
    id: '1',
    role: 'bot',
    content: "Ask about loans or repayments. Chats are saved. Please leave out personal information, passwords and account numbers.",
    timestamp: new Date(),
};

export function AIChatbot() {
    const landing = useLocation().pathname === '/';
    const [, refresh] = useState(0);
    useEffect(() => {
        const reset = () => refresh(value => value + 1);
        window.addEventListener('storage', reset);
        return () => window.removeEventListener('storage', reset);
    }, []);
    const token = getToken();
    return <Conversation key={token || 'guest'} token={token} landing={landing} />;
}

interface Turn {
    question: string;
    response: string;
    sources: string[];
    timestamp: string;
    session_id: string;
}

function displayTurn(turn: Turn, index: number): Message[] {
    const timestamp = new Date(turn.timestamp);
    const refs = turn.sources.length ? '\nGuides: ' + turn.sources.join(', ') : '';
    return [
        { id: 'q' + index, role: 'user', content: turn.question, timestamp },
        { id: 'a' + index, role: 'bot', content: turn.response + refs, timestamp },
    ];
}

function Conversation({ token, landing }: { token: string | null; landing: boolean }) {
    const [isOpen, setIsOpen] = useState(false);
    useEffect(() => {
        const open = () => setIsOpen(true);
        window.addEventListener('loan:chat', open);
        return () => window.removeEventListener('loan:chat', open);
    }, []);
    const [messages, setMessages] = useState<Message[]>([INITIAL_MESSAGE]);
    const [input, setInput] = useState('');
    const [isTyping, setIsTyping] = useState(false);
    const sendingRef = useRef(false);
    const messagesEndRef = useRef<HTMLDivElement>(null);

    const [notice, setNotice] = useState('');
    const scrollToBottom = () => {
        messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    };

    useEffect(() => {
        scrollToBottom();
    }, [messages, notice]);

    const [session, setSession] = useState<string>();
    const [ready, setReady] = useState(false);
    const [ticketBusy, setTicketBusy] = useState(false);
    const ticketPending = useRef(false);
    useEffect(() => {
        if (!isOpen || !token || ready || token !== getToken()) return;
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 8000);
        let active = true;
        fetch(API_BASE_URL + '/chat/history', {
            headers: { Authorization: 'Bearer ' + token }, signal: controller.signal, cache: 'no-store',
        }).then(async response => {
            if (!response.ok) throw new Error();
            const turns: Turn[] = await response.json();
            if (!active || token !== getToken()) return;
            setSession(turns[0]?.session_id);
            setMessages([INITIAL_MESSAGE, ...turns.flatMap(displayTurn)]);
        }).catch(() => {
            if (active) setNotice('History unavailable. Your next message starts a new chat.');
        }).finally(() => {
            clearTimeout(timer);
            if (active) setReady(true);
        });
        return () => { active = false; controller.abort(); };
    }, [isOpen, token, ready]);

    const post = (path: string, body: object) => fetch(API_BASE_URL + path, {
        method: 'POST',
        headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(30000),
    });

    const contactSupport = async () => {
        if (!token || ticketPending.current || token !== getToken()) return;
        if (!window.confirm('Create a support ticket requesting a human reply? Your chat will not be shared.')) return;
        ticketPending.current = true;
        setTicketBusy(true);
        try {
            const response = await post('/tickets', {
                subject: 'Advisor follow-up', category: 'General', priority: 'Medium',
                initial_message: 'Please follow up with me about a loan question in Support.',
            });
            if (!response.ok) throw new Error();
            setNotice('Ticket created. Add details in Dashboard > Support.');
        } catch {
            setNotice('Could not confirm ticket creation. Check Support before retrying.');
        } finally {
            ticketPending.current = false;
            setTicketBusy(false);
        }
    };

    const handleSend = async () => {
        if (!ready || !token || token !== getToken() || sendingRef.current || !input.trim()) return;
        sendingRef.current = true;
        const currentInput = input.trim();
        setInput('');
        setNotice('');
        setIsTyping(true);
        try {
            const response = await post('/chat', { message: currentInput, session_id: session });
            if (response.status === 404) {
                setSession(undefined);
                setMessages([INITIAL_MESSAGE]);
                setNotice('Chat expired. Send again to start a new chat.');
                setInput(currentInput);
                return;
            }
            if (response.status === 401 || response.status === 403) {
                setMessages([INITIAL_MESSAGE]);
                setNotice('Please sign in again.');
                return;
            }
            if (!response.ok) throw new Error();
            const data: Turn = await response.json();
            if (token !== getToken()) return;
            setSession(data.session_id);
            setMessages(prev => [INITIAL_MESSAGE, ...prev.slice(1).slice(-38), ...displayTurn(data, Date.now())]);
        } catch {
            setNotice(getFallbackResponse(currentInput));
            setInput(currentInput);
        } finally {
            sendingRef.current = false;
            setIsTyping(false);
        }
    };

    // Fallback responses when API is unavailable
    const getFallbackResponse = (query: string): string => {
        const lowerQuery = query.toLowerCase();
        if (lowerQuery.includes('hi') || lowerQuery.includes('hello')) return "Hello! I'm your AI Credit Advisor. How can I help you today?";
        return "The private assistant is temporarily unavailable. Please try again shortly. Confirm current loan rates and scheme rules with the official lender or scheme provider.";
    };

    const handleKeyPress = (e: React.KeyboardEvent) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            handleSend();
        }
    };

    return (
        <>
            {/* Floating Chat Button */}
            {!isOpen && !landing && (
                <button
                    onClick={() => setIsOpen(true)}
                    className="fixed bottom-6 right-6 z-50 flex items-center gap-2 px-4 py-3 rounded-full bg-gradient-to-r from-cyan-500 to-teal-500 text-white shadow-lg hover:shadow-xl hover:scale-105 transition-all duration-300 group"
                >
                    <MessageSquare className="w-5 h-5" />
                    <span className="font-medium">AI Advisor</span>
                    <span className="absolute -top-1 -right-1 w-3 h-3 bg-green-400 rounded-full animate-pulse" />
                </button>
            )}

            {/* Chat Window */}
            {isOpen && (
                <div className="fixed bottom-4 right-4 z-50 w-[380px] max-w-[calc(100vw-2rem)] h-[520px] max-h-[calc(100dvh-2rem)] rounded-2xl overflow-hidden shadow-2xl border border-gray-700/50 flex flex-col bg-[#0f1419] animate-in slide-in-from-bottom-5 duration-300">
                    {/* Header */}
                    <div className="flex items-center justify-between px-4 py-3 bg-gradient-to-r from-[#1a2332] to-[#0f1419] border-b border-gray-700/50">
                        <div className="flex items-center gap-3">
                            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-cyan-500/20 to-teal-500/20 flex items-center justify-center border border-cyan-500/30">
                                <Bot className="w-5 h-5 text-cyan-400" />
                            </div>
                            <div>
                                <h3 className="font-semibold text-white text-sm">AI Credit Advisor</h3>
                                <div className="flex items-center gap-1.5">
                                    <span className="w-2 h-2 bg-green-400 rounded-full animate-pulse" />
                            <span className="text-xs text-gray-400">Private assistant</span>
                                </div>
                            </div>
                        </div>
                        <button
                            onClick={() => setIsOpen(false)}
                            aria-label="Close advisor"
                            className="p-2 rounded-lg hover:bg-gray-700/50 transition-colors text-gray-400 hover:text-white"
                        >
                            <X className="w-5 h-5" />
                        </button>
                    </div>

                    {/* Messages */}
                    <div className="flex-1 overflow-y-auto p-4 space-y-4 scrollbar-thin scrollbar-thumb-gray-700 scrollbar-track-transparent">
                        {messages.map((message) => (
                            <div
                                key={message.id}
                                className={`flex gap-3 ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}
                            >
                                {message.role === 'bot' && (
                                    <div className="w-8 h-8 rounded-lg bg-cyan-500/10 flex items-center justify-center flex-shrink-0 border border-cyan-500/20">
                                        <Bot className="w-4 h-4 text-cyan-400" />
                                    </div>
                                )}
                                <div
                                    className={`max-w-[75%] rounded-2xl px-4 py-2.5 ${message.role === 'user'
                                        ? 'bg-gradient-to-r from-cyan-600 to-teal-600 text-white rounded-br-sm'
                                        : 'bg-[#1a2332] text-gray-200 rounded-bl-sm border border-gray-700/50'
                                        }`}
                                >
                                    <p className="text-sm whitespace-pre-line leading-relaxed">{message.content}</p>
                                </div>
                                {message.role === 'user' && (
                                    <div className="w-8 h-8 rounded-lg bg-cyan-500/20 flex items-center justify-center flex-shrink-0">
                                        <User className="w-4 h-4 text-cyan-300" />
                                    </div>
                                )}
                            </div>
                        ))}

                        {isTyping && (
                            <div className="flex gap-3 justify-start">
                                <div className="w-8 h-8 rounded-lg bg-cyan-500/10 flex items-center justify-center flex-shrink-0 border border-cyan-500/20">
                                    <Bot className="w-4 h-4 text-cyan-400" />
                                </div>
                                <div className="bg-[#1a2332] rounded-2xl rounded-bl-sm px-4 py-3 border border-gray-700/50">
                                    <div className="flex gap-1.5">
                                        <span className="w-2 h-2 bg-cyan-400 rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
                                        <span className="w-2 h-2 bg-cyan-400 rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
                                        <span className="w-2 h-2 bg-cyan-400 rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
                                    </div>
                                </div>
                            </div>
                        )}
                        {notice && <p role="status" className="text-xs text-gray-300">{notice}</p>}
                        <div ref={messagesEndRef} />
                    </div>

                    {token && <div className="flex justify-between px-4 py-2 text-xs text-cyan-300">
                        <button disabled={!ready || isTyping} onClick={() => {
                            setSession(undefined);
                            setMessages([INITIAL_MESSAGE]);
                            setNotice('');
                            setInput('');
                        }}>New chat</button>
                        <button disabled={ticketBusy} onClick={contactSupport}>Contact support</button>
                    </div>}
                    {/* Input */}
                    <div className="p-3 border-t border-gray-700/50 bg-[#0a0e14]">
                        <div className="flex items-center gap-2 bg-[#1a2332] rounded-xl px-4 py-2 border border-gray-700/50 focus-within:border-cyan-500/50 transition-colors">
                            <input
                                type="text"
                                value={input}
                                onChange={(e) => setInput(e.target.value)}
                                onKeyPress={handleKeyPress}
                                maxLength={1000}
                                disabled={!token || !ready || isTyping}
                                placeholder={!token ? 'Sign in to chat' : 'Ask about your eligibility...'}
                                className="flex-1 bg-transparent text-white text-sm placeholder-gray-500 outline-none"
                            />
                            <button
                                onClick={handleSend}
                                disabled={!ready || !input.trim() || isTyping}
                                className="p-2 rounded-lg bg-gradient-to-r from-cyan-500 to-teal-500 text-white disabled:opacity-50 disabled:cursor-not-allowed hover:shadow-lg transition-all"
                            >
                                <Send className="w-4 h-4" />
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </>
    );
}

export default AIChatbot;
