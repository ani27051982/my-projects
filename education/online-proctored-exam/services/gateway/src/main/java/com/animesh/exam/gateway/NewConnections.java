// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import io.netty.channel.Channel;
import io.netty.channel.EventLoopGroup;
import org.springframework.boot.reactor.netty.NettyReactiveWebServerFactory;
import org.springframework.boot.web.server.WebServerFactoryCustomizer;
import org.springframework.http.client.ReactorResourceFactory;
import org.springframework.stereotype.Component;
import reactor.netty.http.HttpResources;
import reactor.netty.resources.LoopResources;

/**
 * Takes new connections on a thread of its own. Usually one of the threads that work on requests does it too, and
 * takes only a few each time it comes round. With much to do, whoever came last then waited longest: a student's
 * first request, which is the start of the exam. The requests are worked on by the same threads as before.
 */
@Component
class NewConnections implements WebServerFactoryCustomizer<NettyReactiveWebServerFactory> {
    private static final LoopResources ACCEPT = LoopResources.create("accept", 1, 1, true);

    @Override
    public void customize(NettyReactiveWebServerFactory factory) {
        ReactorResourceFactory threads = new ReactorResourceFactory();
        threads.setUseGlobalResources(false);
        threads.setConnectionProvider(HttpResources.get());
        threads.setLoopResources(new Threads());
        threads.afterPropertiesSet();
        factory.setResourceFactory(threads);
    }

    private static final class Threads implements LoopResources {
        @Override
        public EventLoopGroup onServerSelect(boolean useNative) { return ACCEPT.onServerSelect(useNative); }

        @Override
        public EventLoopGroup onServer(boolean useNative) { return HttpResources.get().onServer(useNative); }

        @Override
        public <C extends Channel> C onChannel(Class<C> type, EventLoopGroup group) {
            return HttpResources.get().onChannel(type, group);
        }

        @Override
        public <C extends Channel> Class<? extends C> onChannelClass(Class<C> type, EventLoopGroup group) {
            return HttpResources.get().onChannelClass(type, group);
        }
    }
}
