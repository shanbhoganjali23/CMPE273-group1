package edu.sjsu.cmpe273.agentmesh.rabbit;

import org.springframework.amqp.core.Binding;
import org.springframework.amqp.core.BindingBuilder;
import org.springframework.amqp.core.Queue;
import org.springframework.amqp.core.QueueBuilder;
import org.springframework.amqp.core.TopicExchange;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class RabbitTopology {
    public static final String EXCHANGE = "agentmesh.orders";
    public static final String ROUTING_CREATED = "order.created";
    public static final String ROUTING_RETRY = "order.retry";
    public static final String ROUTING_DEAD = "order.dead";
    public static final String QUEUE_PROCESS = "orders.process";
    public static final String QUEUE_RETRY = "orders.retry";
    public static final String QUEUE_DLQ = "orders.dlq";

    @Bean
    TopicExchange agentmeshOrders() {
        return new TopicExchange(EXCHANGE, true, false);
    }

    @Bean
    Queue ordersProcess() {
        return QueueBuilder.durable(QUEUE_PROCESS).build();
    }

    @Bean
    Queue ordersRetry() {
        return QueueBuilder.durable(QUEUE_RETRY)
                .deadLetterExchange(EXCHANGE)
                .deadLetterRoutingKey(ROUTING_CREATED)
                .build();
    }

    @Bean
    Queue ordersDlq() {
        return QueueBuilder.durable(QUEUE_DLQ).build();
    }

    @Bean
    Binding processBinding(Queue ordersProcess, TopicExchange agentmeshOrders) {
        return BindingBuilder.bind(ordersProcess).to(agentmeshOrders).with(ROUTING_CREATED);
    }

    @Bean
    Binding retryBinding(Queue ordersRetry, TopicExchange agentmeshOrders) {
        return BindingBuilder.bind(ordersRetry).to(agentmeshOrders).with(ROUTING_RETRY);
    }

    @Bean
    Binding deadBinding(Queue ordersDlq, TopicExchange agentmeshOrders) {
        return BindingBuilder.bind(ordersDlq).to(agentmeshOrders).with(ROUTING_DEAD);
    }
}
